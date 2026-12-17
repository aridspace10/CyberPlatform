import asyncio
import json
import time
from uuid import uuid4

from db.authentication import decode_token
from db.modals import ScenarioToSession, SessionShell
from db.session import get_db
from fastapi import APIRouter, Depends, WebSocket, WebSocketDisconnect
from game.commandline import CommandResult, Interaction
from game.ProcessManager import ProcessState
from jose import JWTError
from network.SessionManger import Player, SessionAlreadyConnected, session_manager
from services.game_persistence import attach_checkpoint, persist_checkpoint
from services.game_state import transition_and_persist
from services.session_service import (
    get_session,
    get_session_shell,
    is_sandbox_session,
    restore_game_state,
)
from services.user_service import get_user_by_id, is_friend
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.orm.attributes import flag_modified

router = APIRouter()
AUTH_TIMEOUT_SECONDS = 5
MAX_JOIN_MESSAGE_LENGTH = 8_192
MAX_WS_MESSAGE_LENGTH = 32_768
MAX_CHAT_LENGTH = 2_000
ACCOUNT_RECHECK_SECONDS = 30


def get_current_path(player: Player) -> str:
    """Return the player's current filesystem path for the terminal prompt."""
    return player.shell.fs.display_path(player.shell.fs.current)


def execute_terminal_input(session, player: Player, raw: str):
    """Run one new command or foreground response and build its wire payload."""
    if player.shell.foreground_pid:
        proc = session.process_manager.get_process(player.shell.foreground_pid)
        if proc and proc.program:
            if raw in ("\x03", "^C"):
                proc.status = ProcessState.TERMINATED
                proc.exit_status = 130
                result = CommandResult(status=130)
            elif proc.status != ProcessState.WAITING_INPUT:
                result = CommandResult(
                    status=1,
                    stderr=["Foreground process is not accepting input"],
                    interaction=Interaction(
                        mode="foreground", prompt=proc.program.prompt
                    ),
                )
            else:
                stdout, stderr = proc.program.receive_input(raw)
                if proc.status == ProcessState.TERMINATED:
                    result = CommandResult(
                        status=proc.exit_status,
                        stdout=stdout,
                        stderr=stderr,
                    )
                else:
                    result = CommandResult(
                        status=1 if stderr else 0,
                        stdout=stdout,
                        stderr=stderr,
                        interaction=Interaction(
                            mode="foreground", prompt=proc.program.prompt
                        ),
                    )
            if proc.status == ProcessState.TERMINATED:
                result = session.commandline.resume_foreground(
                    player.shell, proc, result
                )
            stdout, stderr, status = result.stdout, result.stderr, result.status
            interaction = (
                None
                if result.interaction is None
                else {
                    "mode": result.interaction.mode,
                    "prompt": result.interaction.prompt,
                }
            )
        else:
            player.shell.foreground_pid = None
            stdout = []
            stderr = ["Foreground process is no longer available"]
            interaction = None
            status = 1
        input_kind = "foreground_input"
    else:
        result = session.commandline.enter_command(raw, player.shell)
        stdout, stderr = result.stdout, result.stderr
        status = result.status
        input_kind = "command"
        interaction = (
            None
            if not result.interaction
            else {
                "mode": result.interaction.mode,
                "prompt": result.interaction.prompt,
            }
        )

    return (
        {
            "type": "command_output",
            "stdout": stdout,
            "stderr": stderr,
            "status": status,
            "cwd": get_current_path(player),
            "interaction": interaction,
        },
        status,
        input_kind,
    )


@router.websocket("/ws/{session_id}")
async def websocket_endpoint(
    websocket: WebSocket, session_id: str, db: Session = Depends(get_db)
):
    await websocket.accept()
    try:
        join_text = await asyncio.wait_for(
            websocket.receive_text(), timeout=AUTH_TIMEOUT_SECONDS
        )
    except TimeoutError:
        await websocket.close(code=4408)
        return
    except WebSocketDisconnect:
        return
    except Exception:
        await websocket.close(code=1008)
        return
    if len(join_text) > MAX_JOIN_MESSAGE_LENGTH:
        await websocket.close(code=1009)
        return
    try:
        join_data = json.loads(join_text)
    except (TypeError, ValueError):
        await websocket.close(code=1008)
        return
    if not isinstance(join_data, dict) or not isinstance(join_data.get("token"), str):
        await websocket.close(code=4401)
        return
    try:
        identity = decode_token(join_data["token"])
        user_id = str(int(identity["sub"]))
        expires_at = int(identity["exp"])
    except (JWTError, KeyError, TypeError, ValueError):
        await websocket.close(code=4401)
        return
    user = get_user_by_id(db, int(user_id))
    if user is None or not user.username:
        await websocket.close(code=4401)
        return
    username = identity.get("username")
    if not isinstance(username, str) or not username.strip():
        username = user.username

    try:
        database_id = int(session_id)
    except ValueError:
        database_id = None
    database_session = get_session(db, database_id) if database_id is not None else None
    if database_id is not None and database_session is None:
        await websocket.close(code=4404)
        return
    if (
        database_session is not None
        and database_session.state in ("finished", "closed")
        and session_manager.get_session(session_id) == "404"
    ):
        await websocket.close(code=4404)
        return
    if database_session is not None:
        user = get_user_by_id(db, int(user_id))
        if user is None or not user.username:
            await websocket.close(code=4401)
            return
        username = user.username
        membership = get_session_shell(db, session_id, user_id)
        running_session = session_manager.get_session(session_id)
        current_state = (
            running_session.state
            if running_session != "404"
            else database_session.state
        )
        member_count = db.query(SessionShell).filter_by(SessionID=database_id).count()
        scenario = db.query(ScenarioToSession).filter_by(sessionID=database_id).first()
        config = scenario.config if scenario else {}
        if isinstance(config, str):
            config = json.loads(config)
        play_type = config.get("playType", "SinglePlayer")
        if int(user_id) != database_session.creatorID and (
            play_type == "SinglePlayer"
            or (
                membership is None
                and (
                    current_state != "waiting"
                    or member_count >= 2
                    or database_session.visibility == "private"
                    or (
                        database_session.visibility == "friends_only"
                        and not is_friend(db, int(user_id), database_session.creatorID)
                    )
                )
            )
        ):
            await websocket.close(code=4403)
            return
        if (
            database_session.visibility == "friends_only"
            and int(user_id) != database_session.creatorID
            and not is_friend(db, int(user_id), database_session.creatorID)
        ):
            await websocket.close(code=4403)
            return

    session = session_manager.get_session(session_id)
    if session == "404":
        if database_id is None:
            await websocket.close(code=1008)
            return
        ses_db = database_session
        if ses_db is None:
            await websocket.close()
            return
        session = session_manager.add_session(
            session_id,
            ses_db.name if ses_db.name else "",
            sessionmaker(bind=db.get_bind()),
        )
        session.state = ses_db.state or "waiting"
        session.is_sandbox = is_sandbox_session(db, ses_db.id)
        try:
            restored = restore_game_state(db, session, ses_db.id)
        except Exception:
            restored = False
        if not restored:
            await session_manager.remove_session(session_id)
            await websocket.close(code=1008)
            return
    if database_session is not None:
        attach_checkpoint(session, db)
    if session.state == "running" and session.game_manager.is_expired():
        await session.finish_round_if_ready()
    existing_player = next(
        (player for player in session.players.values() if player.user_id == user_id),
        None,
    )
    if existing_player is not None:
        username = existing_player.username
    elif username in session.players:
        await websocket.close(code=4403)
        return
    if database_session is not None and membership is None:
        db.add(
            SessionShell(
                SessionID=database_id,
                UserID=int(user_id),
                shell=session.game_manager.get_shell(),
            )
        )
        db.commit()
    request_id = str(uuid4())
    try:
        session.ensure_scheduler()
        if username not in session.players:
            shell_db = get_session_shell(db, session_id, user_id)
            if shell_db and shell_db.shell:
                player = Player(websocket, username, user_id)
                shell = shell_db.shell
                player.load_shell(shell)
                session.players[username] = player
        try:
            await session.connect(websocket, username, user_id)
        except SessionAlreadyConnected:
            await websocket.close(code=4409)
            return
        session.logger.record_session_event(
            event="user_connected", user_id=user_id, username=username
        )

        while True:
            request_id = str(uuid4())
            remaining = expires_at - time.time()
            if remaining <= 0:
                await websocket.close(code=4401)
                await session.disconnect(websocket)
                return
            try:
                message_text = await asyncio.wait_for(
                    websocket.receive_text(),
                    timeout=min(remaining, ACCOUNT_RECHECK_SECONDS),
                )
                if len(message_text) > MAX_WS_MESSAGE_LENGTH:
                    await websocket.close(code=1009)
                    await session.disconnect(websocket)
                    return
                data = json.loads(message_text)
            except asyncio.TimeoutError:
                data = None
            except WebSocketDisconnect:
                raise
            except Exception as error:
                session.logger.record_error(
                    request_id=request_id,
                    user_id=user_id,
                    username=username,
                    input_kind="websocket_message",
                    input_text="",
                    error=error,
                )
                session.logger.record_activity(
                    request_id=request_id,
                    user_id=user_id,
                    username=username,
                    input_kind="websocket_message",
                    input_text="",
                    cwd="/",
                    status=1,
                    interaction=None,
                    outcome="exception",
                    error_type=type(error).__name__,
                )
                await session.send_to(
                    websocket,
                    {
                        "type": "command_output",
                        "stdout": [],
                        "stderr": [
                            "Request failed unexpectedly. The error was "
                            "logged for this session."
                        ],
                        "cwd": "/",
                        "interaction": None,
                    },
                )
                continue

            db.expire_all()
            if time.time() >= expires_at or get_user_by_id(db, int(user_id)) is None:
                await websocket.close(code=4401)
                await session.disconnect(websocket)
                return
            if data is None:
                continue

            if (
                database_session is not None
                and database_session.visibility == "friends_only"
                and int(user_id) != database_session.creatorID
                and not is_friend(db, int(user_id), database_session.creatorID)
            ):
                await websocket.close(code=4403)
                await session.disconnect(websocket)
                return

            if not isinstance(data, dict):
                session.logger.record_activity(
                    request_id=request_id,
                    user_id=user_id,
                    username=username,
                    input_kind="websocket_message",
                    input_text=repr(data),
                    cwd="/",
                    status=1,
                    interaction=None,
                    outcome="invalid_request",
                )
                await session.send_to(
                    websocket,
                    {
                        "type": "command_output",
                        "stdout": [],
                        "stderr": ["Invalid request"],
                        "cwd": "/",
                        "interaction": None,
                    },
                )
                continue

            msg_type = data.get("type")
            if msg_type == "chat":
                message = data.get("message")
                if not isinstance(message, str):
                    await session.send_to(websocket, {
                        "type": "system",
                        "message": "Chat messages must be text",
                    })
                    continue
                message = message.strip()
                if not message or len(message) > MAX_CHAT_LENGTH:
                    await session.send_to(websocket, {
                        "type": "system",
                        "message": (
                            f"Chat messages must contain 1 to {MAX_CHAT_LENGTH} "
                            "characters"
                        ),
                    })
                    continue
                await session.broadcast(
                    {
                        "type": "chat",
                        "user": username,
                        "message": message,
                    }
                )

            elif msg_type == "start_game":
                if session.state != "waiting":
                    await session.send_to(
                        websocket, {"type": "system", "message": "Game already started"}
                    )
                elif str(user_id) != str(session.game_manager.creator_id):
                    await session.send_to(
                        websocket,
                        {
                            "type": "system",
                            "message": "Only the host can start the game",
                        },
                    )
                elif len(session.connected_players()) < 2:
                    await session.send_to(
                        websocket,
                        {
                            "type": "system",
                            "message": "Two players are needed to start Versus",
                        },
                    )
                elif session.game_manager.game_type != "MiniGames":
                    await session.send_to(
                        websocket,
                        {
                            "type": "system",
                            "message": "Rounds are only available for MiniGames",
                        },
                    )
                else:
                    try:
                        if database_session is None:
                            await session.set_state("running")
                        else:
                            await transition_and_persist(
                                db, database_session, session, "running"
                            )
                    except ValueError as error:
                        await session.send_to(
                            websocket, {"type": "system", "message": str(error)}
                        )

            elif msg_type == "cancel_background_job":
                player = session.players.get(username)
                pid = data.get("job_id")
                cancelled = (
                    player is not None
                    and isinstance(pid, int)
                    and session.commandline.cancel_background_job(pid, player.shell)
                )
                await session.send_to(
                    websocket,
                    {
                        "type": "background_job_cancelled",
                        "job_id": pid,
                        "cancelled": bool(cancelled),
                    },
                )

            elif msg_type == "reset_sandbox":
                player = session.players.get(username)
                if (
                    not session.is_sandbox
                    or database_session is None
                    or database_session.creatorID != int(user_id)
                    or player is None
                ):
                    await session.send_to(websocket, {
                        "type": "sandbox_reset_error",
                        "message": "Only the sandbox owner can reset this environment.",
                    })
                    continue
                saved_shell = get_session_shell(db, session_id, user_id)
                if saved_shell is None:
                    await session.send_to(websocket, {
                        "type": "sandbox_reset_error",
                        "message": "Sandbox state is unavailable. Please try again.",
                    })
                    continue
                fresh_shell = session.game_manager.get_shell()
                try:
                    saved_shell.shell = fresh_shell
                    flag_modified(saved_shell, "shell")
                    db.commit()
                except Exception:
                    db.rollback()
                    await session.send_to(websocket, {
                        "type": "sandbox_reset_error",
                        "message": "Could not reset Sandbox. Please try again.",
                    })
                    continue
                session.reset_sandbox_player(player, fresh_shell)
                await session.send_to(websocket, {
                    "type": "sandbox_reset",
                    "cwd": "/",
                })

            elif msg_type == "command":
                player = session.players.get(username)
                if not player:
                    continue

                raw = data.get("input", "")
                input_text = raw if isinstance(raw, str) else repr(raw)
                if session.closed:
                    response = {
                        "type": "command_output",
                        "stdout": [],
                        "stderr": ["Session is closed"],
                        "cwd": player.shell.cwd or "/",
                        "interaction": None,
                    }
                    session.logger.record_activity(
                        request_id=request_id,
                        user_id=user_id,
                        username=username,
                        input_kind="command",
                        input_text=input_text,
                        cwd=player.shell.cwd or "/",
                        status=1,
                        interaction=None,
                        outcome="session_closed",
                    )
                    await session.send_to(websocket, response)
                    continue
                input_kind = (
                    "foreground_input" if player.shell.foreground_pid else "command"
                )
                try:
                    response, status, input_kind = execute_terminal_input(
                        session, player, input_text
                    )
                except Exception as error:
                    session.logger.record_error(
                        request_id=request_id,
                        user_id=user_id,
                        username=username,
                        input_kind=input_kind,
                        input_text=input_text,
                        error=error,
                    )
                    session.logger.record_activity(
                        request_id=request_id,
                        user_id=user_id,
                        username=username,
                        input_kind=input_kind,
                        input_text=input_text,
                        cwd=player.shell.cwd or "/",
                        status=1,
                        interaction=None,
                        outcome="exception",
                        error_type=type(error).__name__,
                    )
                    if player.shell.foreground_pid:
                        proc = session.process_manager.get_process(
                            player.shell.foreground_pid
                        )
                        if proc:
                            proc.status = ProcessState.TERMINATED
                        player.shell.foreground_pid = None
                    player.shell.continuation = None
                    status = 1
                    response = {
                        "type": "command_output",
                        "stdout": [],
                        "stderr": [
                            "Command failed unexpectedly. The error was "
                            "logged for this session."
                        ],
                        "status": status,
                        "cwd": player.shell.cwd or "/",
                        "interaction": None,
                    }
                else:
                    session.logger.record_activity(
                        request_id=request_id,
                        user_id=user_id,
                        username=username,
                        input_kind=input_kind,
                        input_text=input_text,
                        cwd=response["cwd"],
                        status=status,
                        interaction=response["interaction"],
                    )
                progressed = False
                if session.state == "running" and status == 0:
                    progressed = session.game_manager.record_attempt(
                        str(player.user_id), player.shell, response["stdout"]
                    )
                if database_session is not None:
                    persist_checkpoint(db, session)
                await session.send_to(websocket, response)
                if progressed:
                    await session.broadcast_game_state()
                    await session.finish_round_if_ready()

    except WebSocketDisconnect:
        session.logger.record_session_event(
            event="user_disconnected", user_id=user_id, username=username
        )
        await session.disconnect(websocket)
    except Exception as error:
        session.logger.record_error(
            request_id=request_id,
            user_id=user_id,
            username=username,
            input_kind="websocket_request",
            input_text="",
            error=error,
        )
        session.logger.record_activity(
            request_id=request_id,
            user_id=user_id,
            username=username,
            input_kind="websocket_request",
            input_text="",
            cwd="/",
            status=1,
            interaction=None,
            outcome="exception",
            error_type=type(error).__name__,
        )
        try:
            await session.send_to(
                websocket,
                {
                    "type": "command_output",
                    "stdout": [],
                    "stderr": [
                        "Request failed unexpectedly. The error was "
                        "logged for this session."
                    ],
                    "cwd": "/",
                    "interaction": None,
                },
            )
        except Exception:
            pass
        await session.disconnect(websocket)
