import json
import logging
import time
from datetime import datetime
from typing import Dict, Literal

from db.authentication import decode_token, get_current_user
from db.modals import GameSession as DatabaseGameSession
from db.modals import (
    JoinRequest,
    Scenario,
    ScenarioToSession,
    SessionShell,
    UserRateLimit,
)
from db.session import get_db
from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from game.GameManager import QUESTION_MODES, GameManager
from jose import JWTError
from network.SessionManger import session_manager
from pydantic import BaseModel, ConfigDict, Field
from services.game_persistence import attach_checkpoint, persist_checkpoint
from services.game_state import transition_and_persist
from services.security_settings import settings
from services.session_logging import SessionLogger
from services.session_service import (
    get_sandbox_session,
    get_scenario_byname,
    get_session,
    restore_game_state,
)
from services.user_service import get_user_by_id, is_friend
from sqlalchemy import text
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session, sessionmaker

router = APIRouter(prefix="/api")
logger = logging.getLogger(__name__)


def enforce_session_creation_limits(db: Session, user_id: int) -> None:
    active_count = (
        db.query(DatabaseGameSession)
        .filter(
            DatabaseGameSession.creatorID == user_id,
            DatabaseGameSession.state.in_(("waiting", "running")),
        )
        .count()
    )
    if active_count >= settings.active_session_limit:
        raise HTTPException(
            status_code=429,
            detail=(
                "Too many active sessions. "
                "Finish a session before creating another."
            ),
        )

    now = int(time.time())
    bucket = now // settings.session_creation_window_seconds
    statement = (
        sqlite_insert(UserRateLimit)
        .values(user_id=user_id, action="session_create", bucket=bucket, count=1)
        .on_conflict_do_update(
            index_elements=["user_id", "action", "bucket"],
            set_={"count": UserRateLimit.count + 1},
        )
        .returning(UserRateLimit.count)
    )
    count = db.execute(statement).scalar_one()
    if count > settings.session_creation_rate_limit:
        retry_after = (
            settings.session_creation_window_seconds
            - now % settings.session_creation_window_seconds
        )
        raise HTTPException(
            status_code=429,
            detail="Session creation limit reached. Try again later.",
            headers={"Retry-After": str(retry_after)},
        )
    db.query(UserRateLimit).filter(
        UserRateLimit.user_id == user_id,
        UserRateLimit.action == "session_create",
        UserRateLimit.bucket < bucket - 2,
    ).delete(synchronize_session=False)


def friend_scope_allows(db: Session, session: DatabaseGameSession, user_id: int):
    return (
        session.visibility != "friends_only"
        or user_id == session.creatorID
        or is_friend(db, user_id, session.creatorID)
    )


def require_session_member(db: Session, session_id: int, user_id: int):
    """Return the session only while this user may access its saved state."""
    session = get_session(db, session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")
    if db.get(SessionShell, (session_id, user_id)) is None or not friend_scope_allows(
        db, session, user_id
    ):
        raise HTTPException(
            status_code=403, detail="You are not a member of this session"
        )
    return session


class StateUpdate(BaseModel):
    state: Literal["running", "finished"]


class CommandSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    selected: bool = False
    options: list[str] = Field(default_factory=list)


class GameOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    difficulty: Literal["Easy", "Medium", "Hard"] = "Easy"
    allowPipes: bool = False
    rounds: int = Field(default=5, ge=1, le=20)
    questionCount: int = Field(default=10, ge=1, le=50)
    timeLimitSeconds: int = Field(default=300, ge=30, le=3600)
    seed: int | None = Field(default=None, ge=0)


class SessionConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=100)
    playType: Literal["SinglePlayer", "Versus"]
    gameType: str = Field(min_length=1)
    visibility: Literal["public", "private", "friends_only"] = "public"
    creatorID: int | None = None
    commands: Dict[str, CommandSelection] = Field(default_factory=dict)
    options: GameOptions


class SessionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    config: SessionConfig


# ################### HELPERS ###################
# def populate_session_from_db(session_id: int, db: Session = Depends(get_db)):
#     ses_db = get_session(db, session_id)
#     if ses_db == None:
#         return {
#             "details": "Session does not exist"
#         }
#     ses = GameSession(str(session_id))
#     shells = get_session_shells(db, str(session_id))
#     for shell in shells:
#         p = Player()


################### ROUTERS ###################
@router.get("/sessions")
def list_sessions(
    credentials: HTTPAuthorizationCredentials | None = Depends(
        HTTPBearer(auto_error=False)
    ),
    db: Session = Depends(get_db),
):
    user_id = None
    if credentials is not None:
        try:
            user_id = int(decode_token(credentials.credentials)["sub"])
        except (JWTError, KeyError, TypeError, ValueError):
            pass
    sessions = []
    for saved in db.query(DatabaseGameSession).order_by(DatabaseGameSession.id.desc()):
        scenario = db.query(ScenarioToSession).filter_by(sessionID=saved.id).first()
        scenario_type = db.get(Scenario, scenario.scenarioID) if scenario else None
        if scenario_type is None or scenario_type.name == "Tutorial":
            continue
        config = scenario.config or {}
        if isinstance(config, str):
            try:
                config = json.loads(config)
            except json.JSONDecodeError:
                continue
        if not isinstance(config, dict):
            continue
        runtime = session_manager.get_session(str(saved.id))
        state = runtime.state if runtime != "404" else saved.state
        if state in ("finished", "closed"):
            continue
        member_count = db.query(SessionShell).filter_by(SessionID=saved.id).count()
        member = (
            user_id is not None
            and db.get(SessionShell, (saved.id, user_id)) is not None
        )
        if not member and (
            config.get("playType") != "Versus"
            or state != "waiting"
            or member_count >= 2
        ):
            continue
        if saved.visibility == "private" and not member:
            continue
        if saved.visibility == "friends_only" and (
            user_id is None or not friend_scope_allows(db, saved, user_id)
        ):
            continue
        sessions.append(
            {
                "id": str(saved.id),
                "name": saved.name,
                "connected_players": (
                    len(runtime.connected_players()) if runtime != "404" else 0
                ),
                "joined_players": member_count,
                "state": state,
                "visibility": saved.visibility,
                "play_type": config.get("playType"),
                "member": member,
            }
        )
    return {"sessions": sessions}


@router.post("/session_create", status_code=201)
async def session_create(
    body: SessionCreate,
    user_id: int = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Persist a session and register its complete config with GameManager."""
    # Serialize the quota check and allocation across SQLite workers.
    db.execute(text("BEGIN IMMEDIATE"))
    config = body.config

    if get_user_by_id(db, user_id) is None:
        raise HTTPException(status_code=404, detail="Creator not found")

    scenario = get_scenario_byname(db, config.gameType)
    if scenario is None:
        raise HTTPException(status_code=404, detail="Game type not found")
    if scenario.name != "MiniGames":
        raise HTTPException(
            status_code=422,
            detail=(
                "Only MiniGames sessions can be created here; use Sandbox for Tutorial"
            ),
        )
    selected_commands = {
        name for name, selection in config.commands.items() if selection.selected
    }
    if not selected_commands:
        raise HTTPException(status_code=422, detail="Select a command for MiniGames")
    if selected_commands - set(QUESTION_MODES):
        raise HTTPException(
            status_code=422,
            detail="A selected command has no MiniGames questions",
        )
    for command in selected_commands & set(QUESTION_MODES):
        unknown_options = set(config.commands[command].options) - set(
            QUESTION_MODES[command]
        )
        if unknown_options:
            raise HTTPException(
                status_code=422,
                detail=f"Unsupported {command} option: {sorted(unknown_options)[0]}",
            )
    enforce_session_creation_limits(db, user_id)

    initial_state = "running" if config.playType == "SinglePlayer" else "waiting"
    config_data = config.model_dump()
    if config_data["options"]["seed"] is None:
        del config_data["options"]["seed"]
    config_data["creatorID"] = user_id
    runtime_session = None

    try:
        database_session = DatabaseGameSession(
            name=config.name,
            creatorID=user_id,
            state=initial_state,
            visibility=config.visibility,
        )
        db.add(database_session)
        db.flush()

        runtime_session = session_manager.add_session(
            str(database_session.id), config.name,
            sessionmaker(bind=db.get_bind()),
        )
        runtime_session.state = initial_state
        runtime_session.game_manager.set_config(config_data)
        if config.playType == "SinglePlayer":
            runtime_session.game_manager.start_round([str(user_id)])

        db.add(
            ScenarioToSession(
                scenarioID=scenario.id,
                sessionID=database_session.id,
                config=runtime_session.game_manager.gen_config,
            )
        )
        db.add(
            SessionShell(
                SessionID=database_session.id,
                UserID=user_id,
                shell=runtime_session.game_manager.get_shell(),
            )
        )
        persist_checkpoint(db, runtime_session, commit=False)
        db.commit()
        attach_checkpoint(runtime_session, db)
    except Exception:
        db.rollback()
        if runtime_session is not None:
            await session_manager.remove_session(runtime_session.session_id)
        raise

    return {
        "session_id": database_session.id,
        "state": initial_state,
        "play_type": config.playType,
        "visibility": config.visibility,
    }


@router.post("/session/{session_id}/requests", status_code=201)
def request_session_join(
    session_id: int,
    user_id: int = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    session = get_session(db, session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")
    if session.visibility != "private":
        raise HTTPException(
            status_code=400, detail="This session does not need approval"
        )
    scenario = db.query(ScenarioToSession).filter_by(sessionID=session_id).first()
    config = scenario.config if scenario else {}
    if isinstance(config, str):
        config = json.loads(config)
    if config.get("playType") != "Versus":
        raise HTTPException(
            status_code=403, detail="Single-player sessions cannot be joined"
        )
    if db.get(SessionShell, (session_id, user_id)) is not None:
        return {"status": "approved"}
    active = session_manager.get_session(str(session_id))
    state = active.state if active != "404" else session.state
    if (
        state != "waiting"
        or db.query(SessionShell).filter_by(SessionID=session_id).count() >= 2
    ):
        raise HTTPException(
            status_code=409, detail="Session is full or already started"
        )
    request = db.get(JoinRequest, (session_id, user_id))
    if request is None:
        db.add(
            JoinRequest(SessionID=session_id, UserID=user_id, date=datetime.utcnow())
        )
        db.commit()
    return {"status": "pending"}


@router.get("/session/{session_id}/access")
def session_access(
    session_id: int,
    user_id: int = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    session = get_session(db, session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")
    scenario = db.query(ScenarioToSession).filter_by(sessionID=session_id).first()
    config = scenario.config if scenario else {}
    if isinstance(config, str):
        config = json.loads(config)
    member = db.get(SessionShell, (session_id, user_id)) is not None
    pending = db.get(JoinRequest, (session_id, user_id)) is not None
    runtime = session_manager.get_session(str(session_id))
    state = runtime.state if runtime != "404" else session.state
    member_count = db.query(SessionShell).filter_by(SessionID=session_id).count()
    if (
        session.visibility == "friends_only"
        and user_id != session.creatorID
        and not is_friend(db, user_id, session.creatorID)
    ):
        status = "denied"
    elif member:
        status = "member"
    elif (
        config.get("playType") == "SinglePlayer"
        or state != "waiting"
        or member_count >= 2
    ):
        status = "denied"
    elif session.visibility == "private":
        status = "pending" if pending else "requestable"
    else:
        status = "joinable"
    return {
        "name": session.name,
        "visibility": session.visibility,
        "status": status,
        "is_host": session.creatorID == user_id,
    }


@router.get("/session/{session_id}/requests")
def list_session_requests(
    session_id: int,
    user_id: int = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    session = get_session(db, session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")
    if session.creatorID != user_id:
        raise HTTPException(status_code=403, detail="Only the host can view requests")
    requests = db.query(JoinRequest).filter(JoinRequest.SessionID == session_id).all()
    return {
        "requests": [
            {"user_id": request.UserID, "username": user.username}
            for request in requests
            if (user := get_user_by_id(db, request.UserID)) is not None
        ]
    }


@router.post("/session/{session_id}/requests/{requester_id}/accept")
def accept_session_request(
    session_id: int,
    requester_id: int,
    user_id: int = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    session = get_session(db, session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")
    if session.creatorID != user_id:
        raise HTTPException(status_code=403, detail="Only the host can accept requests")
    request = db.get(JoinRequest, (session_id, requester_id))
    if request is None:
        raise HTTPException(status_code=404, detail="Join request not found")
    active = session_manager.get_session(str(session_id))
    state = active.state if active != "404" else session.state
    if (
        state != "waiting"
        or db.query(SessionShell).filter_by(SessionID=session_id).count() >= 2
    ):
        raise HTTPException(
            status_code=409, detail="Session is full or already started"
        )
    scenario = db.query(ScenarioToSession).filter_by(sessionID=session_id).first()
    if scenario is None:
        raise HTTPException(status_code=409, detail="Session configuration unavailable")
    runtime = session_manager.get_session(str(session_id))
    if runtime == "404":
        runtime = session_manager.add_session(
            str(session_id), session.name or "", sessionmaker(bind=db.get_bind())
        )
        runtime.state = session.state or "waiting"
        runtime.game_manager.set_config(scenario.config)
    db.add(
        SessionShell(
            SessionID=session_id,
            UserID=requester_id,
            shell=runtime.game_manager.get_shell(),
        )
    )
    db.delete(request)
    db.commit()
    return {"status": "approved"}


@router.post("/session/{session_id}/requests/{requester_id}/decline")
def decline_session_request(
    session_id: int,
    requester_id: int,
    user_id: int = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    session = get_session(db, session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")
    if session.creatorID != user_id:
        raise HTTPException(
            status_code=403, detail="Only the host can decline requests"
        )
    request = db.get(JoinRequest, (session_id, requester_id))
    if request is None:
        raise HTTPException(status_code=404, detail="Join request not found")
    db.delete(request)
    db.commit()
    return {"status": "declined"}


@router.post("/sandbox/{user_id}")
async def get_sandbox(
    user_id: str,
    current_user_id: int = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if str(current_user_id) != user_id:
        raise HTTPException(
            status_code=403, detail="You cannot create another user's sandbox"
        )
    # get sandbox from db if exist
    tut = get_sandbox_session(db, int(user_id))
    if tut is None:
        scenario = get_scenario_byname(db, "Tutorial")
        if scenario is None:
            raise HTTPException(
                status_code=503,
                detail="Sandbox is unavailable: Tutorial configuration is missing",
            )
        try:
            config = scenario.config
            if isinstance(config, str):
                config = json.loads(config)
            if (
                not isinstance(config, dict)
                or config.get("name") != "Tutorial"
                or config.get("gameType", "Tutorial") != "Tutorial"
            ):
                raise ValueError("Invalid Tutorial configuration")
            game_manager = GameManager()
            game_manager.set_config(config)
            shell = game_manager.get_shell()
        except (ValueError, TypeError, AttributeError, KeyError):
            logger.exception("Invalid Tutorial configuration")
            raise HTTPException(
                status_code=503,
                detail="Sandbox is unavailable: Tutorial configuration is invalid",
            ) from None

        session_id = None
        try:
            database_session = DatabaseGameSession(
                name="Sandbox", creatorID=current_user_id, state="running"
            )
            db.add(database_session)
            db.flush()
            session_id = str(database_session.id)
            session = session_manager.add_session(
                session_id, "Sandbox", sessionmaker(bind=db.get_bind())
            )
            session.is_sandbox = True
            session.state = "running"
            session.game_manager = game_manager
            session.game_manger = game_manager
            db.add(ScenarioToSession(
                scenarioID=scenario.id,
                sessionID=database_session.id,
                config=game_manager.gen_config,
            ))
            db.add(SessionShell(
                SessionID=database_session.id,
                UserID=current_user_id,
                shell=shell,
            ))
            db.commit()
        except Exception:
            db.rollback()
            if session_id is not None:
                await session_manager.remove_session(session_id)
            logger.exception("Could not create Sandbox")
            raise HTTPException(
                status_code=500, detail="Could not create Sandbox. Please try again"
            ) from None
        return {"session_id": database_session.id}
    else:
        session_id = str(tut.id)
        session = session_manager.get_session(session_id)
        if session == "404":
            session = session_manager.add_session(
                session_id, "Sandbox", sessionmaker(bind=db.get_bind())
            )
            session.state = "running"
            session.is_sandbox = True
            try:
                restored = restore_game_state(db, session, tut.id)
            except (ValueError, TypeError, KeyError, AttributeError):
                restored = False
            if not restored:
                await session_manager.remove_session(session_id)
                raise HTTPException(
                    status_code=503,
                    detail="Sandbox is unavailable: saved configuration is invalid",
                )
        session.is_sandbox = True
        if session.checkpoint is None:
            attach_checkpoint(session, db)
        return {"session_id": tut.id}


@router.get("/shells")
async def get_shells(
    user_id: int = Depends(get_current_user), db: Session = Depends(get_db)
):
    shells = db.query(SessionShell).filter_by(UserID=user_id).all()
    return {
        "shells": [
            shell
            for shell in shells
            if (session := get_session(db, shell.SessionID)) is not None
            and friend_scope_allows(db, session, user_id)
        ]
    }


@router.post("/sessions/{session_id}/state")
async def update_session_state(
    session_id: str,
    body: StateUpdate,
    user_id: int = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    database_session = get_session(db, int(session_id))
    if database_session is None:
        raise HTTPException(status_code=404, detail="Session not found")
    if database_session.creatorID != user_id:
        raise HTTPException(
            status_code=403, detail="Only the host can change session state"
        )
    runtime = session_manager.get_session(session_id)
    if runtime == "404":
        raise HTTPException(status_code=404, detail="Session runtime not found")
    try:
        await transition_and_persist(db, database_session, runtime, body.state)
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error

    return {"session_id": session_id, "state": body.state}


@router.post("/sessions/{session_id}/close")
async def close_session(
    session_id: int,
    user_id: int = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    saved = get_session(db, session_id)
    if saved is None:
        raise HTTPException(status_code=404, detail="Session not found")
    if saved.creatorID != user_id:
        raise HTTPException(status_code=403, detail="Only the host can close a session")
    sandbox = get_sandbox_session(db, user_id)
    if sandbox is not None and sandbox.id == saved.id:
        raise HTTPException(status_code=400, detail="Use Exit to leave Sandbox")
    runtime = session_manager.get_session(str(session_id))
    state = (
        "finished"
        if (
            (runtime != "404" and runtime.state == "finished")
            or saved.state == "finished"
        )
        else "closed"
    )
    if runtime != "404":
        if not session_manager.persist_session(runtime, state=state, db=db):
            raise HTTPException(status_code=500, detail="Could not close session")
        for websocket in list(runtime.connections):
            try:
                await websocket.close(code=1001)
            except Exception:
                pass
        await session_manager.remove_session(str(session_id))
    else:
        saved.state = state
        db.commit()
    return {"session_id": str(session_id), "state": state}


@router.post("/sessions/{session_id}/save")
async def save_session_state(
    session_id: str,
    user_id: int = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_session_member(db, int(session_id), user_id)
    ses = session_manager.get_session(session_id)
    if ses == "404":
        raise HTTPException(status_code=404, detail="Session not found")
    player = next(
        (player for player in ses.players.values() if int(player.user_id) == user_id),
        None,
    )
    if player is not None:
        persist_checkpoint(db, ses)
    return {"status": "saved"}


@router.get("/scenarios")
async def get_scenarios(db: Session = Depends(get_db)):
    return {"scenarios": db.query(Scenario).all()}


@router.get("/session/{session_id}")
def get_session_data(
    session_id: int,
    user_id: int = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_session_member(db, session_id, user_id)
    session = session_manager.get_session(str(session_id))
    if session == "404":
        raise HTTPException(status_code=404, detail="Session not found")

    game_data = session.game_manager.get_game_data(session.name, str(user_id))
    game_data["isSandbox"] = session.is_sandbox
    return {
        "details": "Found",
        "name": session.name,
        "state": session.state,
        "gameData": game_data,
    }


@router.get("/session/{session_id}/diagnostics")
def download_session_diagnostics(
    session_id: int,
    user_id: int = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_session_member(db, session_id, user_id)

    runtime_session = session_manager.get_session(str(session_id))
    logger = (
        runtime_session.logger
        if runtime_session != "404"
        else SessionLogger(str(session_id))
    )
    archive = logger.export_user_archive(str(user_id))
    return Response(
        content=archive,
        media_type="application/zip",
        headers={
            "Content-Disposition": (
                f'attachment; filename="session-{session_id}-diagnostics.zip"'
            )
        },
    )


@router.get("/db/session/{session_id}")
def debug_session(
    session_id: int,
    user_id: int = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    # 1. Get session
    session = require_session_member(db, session_id, user_id)

    # 2. Get scenario mapping
    scenario_link = (
        db.query(ScenarioToSession)
        .filter(ScenarioToSession.sessionID == session_id)
        .first()
    )

    scenario = None
    if scenario_link:
        scenario = (
            db.query(Scenario).filter(Scenario.id == scenario_link.scenarioID).first()
        )

    # 3. Get all shells (players in session)
    own_shell = db.get(SessionShell, (session_id, user_id))

    # 4. Build response
    return {
        "session": {
            "id": session.id,
            "name": session.name,
            "creatorID": session.creatorID,
            "state": session.state,
        },
        "scenario": {
            "id": scenario.id if scenario else None,
            "config": scenario_link.config if scenario_link else None,
            "base": scenario.config if scenario else None,
        },
        "players": [{"userID": own_shell.UserID, "shell": own_shell.shell}],
    }
