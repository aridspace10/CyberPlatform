import asyncio
import logging
from time import monotonic
from typing import Dict, Literal, Set

from db.modals import GameSession as SavedGameSession
from db.modals import SessionShell
from db.session import SessionLocal
from fastapi import WebSocket
from game.commandline import CommandLine, CommandResult
from game.Events import ProcessTerminatedEvent
from game.filesystem import FileSystem
from game.GameManager import GameManager
from game.identity import EffectiveIdentity
from game.inode import NodeType
from game.NetworkManager import NetworkManager
from game.ProcessManager import ProcessManager
from game.Scheduler import Scheduler
from game.ShellState import ShellState
from services.session_logging import SessionLogger

logger = logging.getLogger(__name__)

# Connected games may run for a day. Empty lobbies, abandoned games, and
# completed scoreboards have shorter retention. Sandbox data remains in the DB.
CONNECTED_MAX_AGE = 24 * 60 * 60
WAITING_IDLE_SECONDS = 60 * 60
RUNNING_IDLE_SECONDS = 30 * 60
SANDBOX_IDLE_SECONDS = 15 * 60
FINISHED_SECONDS = 5 * 60

Username = str


class SessionAlreadyConnected(Exception):
    """A user already has an active socket in this game session."""


class Player:
    def __init__(self, websocket: WebSocket | None, username: str, user_id: str):
        self.websocket = websocket
        self.username = username
        self.user_id = user_id
        self.shell = ShellState()
        self.shell.fs = FileSystem()
        self.background_completions: list[dict] = []
        self.shell.identity = EffectiveIdentity.for_session(username, user_id)
        self.shell.fs.identity = self.shell.identity

    def serialize(self) -> dict:
        return {
            "vars": self.shell.vars,
            "cmds": self.shell.commands,
            "fs": self.shell.fs.to_dict(),
            "allowPipes": self.shell.allow_pipes,
            "cwd": self.shell.fs.display_path(self.shell.fs.current),
        }

    def load_shell(self, data: dict) -> None:
        self.shell.commands = list(data["cmds"])
        self.shell.allow_pipes = data.get("allowPipes", True)
        self.shell.vars = dict(data["vars"])
        self.shell.fs.from_dict(data["fs"])
        self.shell.fs.identity = self.shell.identity
        cwd = data.get("cwd", "/")
        current = self.shell.fs.resolve(cwd)
        if (
            current is not None
            and not isinstance(current, str)
            and current.get_type() == NodeType.DIRECTORY
        ):
            self.shell.fs.current = current
            self.shell.fs.cwd = cwd
            self.shell.cwd = cwd


class GameSession:
    def __init__(self, session_id: str):
        # Basic Info
        self.session_id = session_id
        self.logger = SessionLogger(session_id)
        self.state = "waiting"
        self.name = "Test"
        self.is_sandbox = False
        self.closed = False
        self.manager: SessionManager | None = None
        self.session_factory = SessionLocal
        self.created_at = monotonic()
        self.idle_since: float | None = self.created_at
        self.finished_at: float | None = None

        # Player and Connecitons
        self.players: Dict[Username, Player] = {}
        self.connections: Dict[WebSocket, Username] = {}

        # Setup machine
        self.process_manager = ProcessManager()
        self.process_manager.boot()
        self.game_manager = GameManager()
        # Keep the old misspelled attribute working while callers migrate.
        self.game_manger = self.game_manager

        self.scheduler = Scheduler(self.process_manager)
        self.scheduler_task: asyncio.Task[None] | None = None

        self.network_manager = NetworkManager()

        self.commandline = CommandLine(self.process_manager, self.network_manager)

        self.requests: Set[Username] = set()
        self.checkpoint = None

    def __str__(self) -> str:
        return f"SessionID: {self.session_id}, name: {self.name}, state: {self.state}"

    def get_player(self, websocket: WebSocket) -> Player | None:
        username = self.connections.get(websocket)
        if not username:
            return None
        return self.players.get(username)

    def connected_players(self) -> list[Player]:
        """Return each currently connected participant once."""
        players: dict[str, Player] = {}
        for websocket, username in self.connections.items():
            player = self.players.get(username)
            if player is not None and player.websocket is websocket:
                players[str(player.user_id)] = player
        return list(players.values())

    def lobby_state(self, player_id: str | None = None) -> dict:
        data = self.game_manager.get_game_data(self.name, player_id)
        data["isSandbox"] = self.is_sandbox
        names = {
            str(player.user_id): player.username for player in self.players.values()
        }
        for entry in data["leaderboard"]:
            entry["name"] = names.get(entry["playerID"], entry["playerID"])
        return {
            "type": "lobby_update",
            "players": [p.username for p in self.connected_players()],
            "state": self.state,
            "session": self.session_id,
            "name": self.name,
            "gameData": data,
            "cwd": next(
                (
                    player.shell.cwd
                    for player in self.players.values()
                    if str(player.user_id) == player_id
                ),
                "/",
            ),
        }

    async def start_round(self, *, broadcast: bool = True) -> None:
        shell_data = self.game_manager.start_round(
            [str(player.user_id) for player in self.players.values()]
        )
        for player in self.players.values():
            player.shell = ShellState()
            player.shell.identity = EffectiveIdentity.for_session(
                player.username, player.user_id
            )
            player.shell.commands = list(shell_data["cmds"])
            player.shell.allow_pipes = shell_data["allowPipes"]
            player.shell.vars = shell_data["vars"].copy()
            player.shell.fs.from_dict(shell_data["fs"])
            player.shell.fs.identity = player.shell.identity
        self.state = "running"
        if broadcast:
            if self.checkpoint is not None:
                self.checkpoint()
            await self.broadcast_game_state()

    async def finish_round_if_ready(self) -> None:
        if self.state != "running" or not self.game_manager.questions:
            return
        player_ids = [str(player.user_id) for player in self.connected_players()]
        if not self.game_manager.is_expired() and not self.game_manager.all_finished(
            player_ids
        ):
            return
        if self.game_manager.round_number < self.game_manager.num_rounds:
            await self.start_round()
        else:
            await self.set_state("finished")
            if self.manager is not None:
                self.manager.persist_session(self, state="finished")

    async def broadcast_game_state(self) -> None:
        for websocket, username in list(self.connections.items()):
            player = self.players.get(username)
            if player is not None:
                try:
                    await self.send_to(websocket, self.lobby_state(str(player.user_id)))
                except Exception:
                    self.connections.pop(websocket, None)

    async def scheduler_loop(self):
        while True:
            if self.state == "finished" and self.finished_at is not None:
                remaining = FINISHED_SECONDS - (monotonic() - self.finished_at)
                await asyncio.sleep(max(0, remaining))
                if (
                    self.manager is not None
                    and await self.manager.expire_session(self.session_id)
                ):
                    return
                await asyncio.sleep(60)
                continue
            if self.manager is not None and self.expired():
                if await self.manager.expire_session(self.session_id):
                    return
                await asyncio.sleep(60)
                continue
            self.scheduler.tick()
            await self.finish_round_if_ready()

            while self.process_manager.events:
                event = self.process_manager.events.pop(0)
                if isinstance(event, ProcessTerminatedEvent):
                    for player in self.players.values():
                        if event.process.pid in player.shell.background_jobs:
                            command = player.shell.background_jobs.pop(
                                event.process.pid
                            )
                            player.shell.background_children.pop(
                                event.process.pid, None
                            )
                            completion = {
                                "type": "background_job_complete",
                                "job_id": event.process.pid,
                                "command": command,
                                "stdout": event.process.stdout.copy(),
                                "stderr": event.process.stderr.copy(),
                                "status": event.process.exit_status,
                            }
                            if player.websocket:
                                try:
                                    await self.send_to(player.websocket, completion)
                                except Exception:
                                    player.background_completions.append(completion)
                            else:
                                player.background_completions.append(completion)
                        if player.shell.foreground_pid == event.process.pid:
                            had_continuation = player.shell.continuation is not None
                            try:
                                result = self.commandline.resume_foreground(
                                    player.shell,
                                    event.process,
                                    CommandResult(
                                        status=event.process.exit_status,
                                        stdout=event.process.stdout.copy(),
                                        stderr=event.process.stderr.copy(),
                                    ),
                                )
                            except Exception:
                                result = CommandResult(
                                    status=1,
                                    stderr=["Foreground continuation failed"],
                                )
                            if had_continuation and player.websocket:
                                path_parts = []
                                node = player.shell.fs.current
                                while node is not None:
                                    if node.name:
                                        path_parts.append(node.name)
                                    node = node.parent
                                interaction = (
                                    None
                                    if result.interaction is None
                                    else {
                                        "mode": result.interaction.mode,
                                        "prompt": result.interaction.prompt,
                                    }
                                )
                                await self.send_to(
                                    player.websocket,
                                    {
                                        "type": "command_output",
                                        "stdout": result.stdout,
                                        "stderr": result.stderr,
                                        "cwd": "/" + "/".join(reversed(path_parts)),
                                        "interaction": interaction,
                                    },
                                )
                            if player.websocket and player.shell.foreground_pid is None:
                                await self.send_to(
                                    player.websocket,
                                    {
                                        "type": "terminal_state",
                                        "busy": False,
                                        "mode": None,
                                        "prompt": None,
                                    },
                                )

            await asyncio.sleep(1)

    def expired(self, now: float | None = None) -> bool:
        now = monotonic() if now is None else now
        if self.state == "finished":
            return (
                self.finished_at is not None
                and now - self.finished_at >= FINISHED_SECONDS
            )
        if not self.connections and self.idle_since is None:
            self.idle_since = now
        if self.idle_since is not None:
            limit = (
                SANDBOX_IDLE_SECONDS if self.is_sandbox else
                WAITING_IDLE_SECONDS if self.state == "waiting" else
                RUNNING_IDLE_SECONDS
            )
            return now - self.idle_since >= limit
        return now - self.created_at >= CONNECTED_MAX_AGE

    def ensure_scheduler(self) -> asyncio.Task[None]:
        if self.scheduler_task is None or self.scheduler_task.done():
            self.scheduler_task = asyncio.create_task(self.scheduler_loop())
        return self.scheduler_task

    async def stop_scheduler(self) -> None:
        self.closed = True
        self.cancel_background_jobs()
        task = self.scheduler_task
        if task is None:
            return

        if not task.done() and task is not asyncio.current_task():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        self.scheduler_task = None

    def cancel_background_jobs(self) -> None:
        for player in self.players.values():
            for pid in list(player.shell.background_jobs):
                self.commandline.cancel_background_job(pid, player.shell)
                for child in player.shell.background_children.pop(pid, []):
                    self.process_manager.processes.pop(child.pid, None)
                self.process_manager.processes.pop(pid, None)
                player.shell.background_jobs.pop(pid, None)

    def finalize_finished_state(self) -> None:
        self.finished_at = monotonic()
        self.cancel_background_jobs()

    async def set_state(self, new_state: str, *, broadcast: bool = True) -> None:
        """Apply a legal gameplay transition, including its game-manager effects."""
        if new_state == "running" and self.state == "waiting":
            if (
                self.game_manager.play_type != "Versus"
                or self.game_manager.game_type != "MiniGames"
            ):
                raise ValueError("Only a Versus MiniGame lobby can be started")
            if len(self.connected_players()) < 2:
                raise ValueError("Two connected players are needed to start Versus")
            await self.start_round(broadcast=broadcast)
            return
        if new_state == "finished" and self.state == "running":
            manager = self.game_manager
            if not manager.questions or manager.round_number != manager.num_rounds:
                raise ValueError("The final round has not started")
            player_ids = [str(player.user_id) for player in self.connected_players()]
            if not manager.is_expired() and not manager.all_finished(player_ids):
                raise ValueError("The final round is still in progress")
            all_player_ids = [str(player.user_id) for player in self.players.values()]
            if manager.all_finished(all_player_ids):
                manager.finish_reason = "all_questions_completed"
            elif manager.is_expired():
                manager.finish_reason = "time_expired"
            else:
                manager.finish_reason = "rounds_exhausted"
            manager.finished = True
            self.state = "finished"
            if broadcast:
                self.finalize_finished_state()
                if self.checkpoint is not None:
                    self.checkpoint()
                await self.broadcast_game_state()
            return
        raise ValueError(
            f"Cannot change session state from {self.state} to {new_state}"
        )

    def reset_sandbox_player(self, player: Player, shell_data: dict) -> None:
        """Replace the sandbox's live shell and simulated machine with a fresh one."""
        fresh_shell = Player(player.websocket, player.username, player.user_id).shell
        fresh_shell.commands = list(shell_data["cmds"])
        fresh_shell.allow_pipes = shell_data.get("allowPipes", True)
        fresh_shell.vars = shell_data["vars"].copy()
        fresh_shell.fs.from_dict(shell_data["fs"])
        fresh_shell.fs.identity = fresh_shell.identity

        self.process_manager = ProcessManager()
        self.process_manager.boot()
        self.scheduler = Scheduler(self.process_manager)
        self.network_manager = NetworkManager()
        self.commandline = CommandLine(self.process_manager, self.network_manager)
        player.shell = fresh_shell
        player.background_completions.clear()

    async def connect(self, websocket: WebSocket, username: str, user_id: str):
        if username in self.players and self.players[username].user_id != user_id:
            raise ValueError("Username belongs to another session player")
        if username in self.connections.values():
            raise SessionAlreadyConnected
        self.connections[websocket] = username
        self.idle_since = None

        if username not in self.players:
            # First time joining
            player = Player(websocket, username, user_id)
            if self.state == "running" and self.game_manager.questions:
                shell_data = self.game_manager.get_shell()
                player.shell.commands = list(shell_data["cmds"])
                player.shell.allow_pipes = shell_data["allowPipes"]
                player.shell.vars = shell_data["vars"].copy()
                player.shell.fs.from_dict(shell_data["fs"])
                player.shell.fs.identity = player.shell.identity
            self.players[username] = player
        else:
            # Reconnecting
            self.players[username].websocket = websocket
            player = self.players[username]
            while player.background_completions:
                completion = player.background_completions[0]
                try:
                    await self.send_to(websocket, completion)
                except Exception:
                    player.websocket = None
                    raise
                player.background_completions.pop(0)

        await self.broadcast(
            {"type": "system", "message": f"{username} joined session"}
        )

        await self.broadcast_game_state()

    async def disconnect(self, websocket: WebSocket):
        username = self.connections.pop(websocket, None)
        if not username:
            return

        player = self.players.get(username)
        if player and player.websocket is websocket:
            player.websocket = None
        if not self.connections:
            self.idle_since = monotonic()

        await self.broadcast({"type": "system", "message": f"{username} disconnected"})
        await self.broadcast_game_state()

    async def broadcast(self, message: dict):
        dead = []

        for ws in self.connections:
            try:
                await ws.send_json(message)
            except Exception:
                dead.append(ws)

        for ws in dead:
            self.connections.pop(ws, None)

    async def send_to(self, websocket: WebSocket, message: dict):
        await websocket.send_json(message)


class SessionManager:
    def __init__(self):
        self.sessions: Dict[str, GameSession] = {}
        self.session_factory = SessionLocal

    def get_session(self, session_id: str) -> GameSession | Literal["404"]:
        if session_id not in self.sessions:
            return "404"
        return self.sessions[session_id]

    def add_session(self, session_id: str, name: str, session_factory=None):
        new_session = GameSession(session_id)
        new_session.name = name
        new_session.manager = self
        new_session.session_factory = session_factory or self.session_factory
        new_session.ensure_scheduler()
        self.sessions[session_id] = new_session
        return self.sessions[session_id]

    async def remove_session(self, session_id: str) -> bool:
        session = self.sessions.pop(session_id, None)
        if session is None:
            return False
        await session.stop_scheduler()
        return True

    def persist_session(self, session: GameSession, state: str | None = None,
                        db=None) -> bool:
        if not session.session_id.isdecimal():
            return True
        owned_db = db is None
        db = db or session.session_factory()
        try:
            saved = db.get(SavedGameSession, int(session.session_id))
            if saved is None:
                return False
            if state is not None:
                saved.state = state
            for player in session.players.values():
                shell = db.get(SessionShell, (saved.id, int(player.user_id)))
                if shell is not None:
                    shell.shell = player.serialize()
            db.commit()
            return True
        except Exception:
            db.rollback()
            logger.exception("Could not persist session %s", session.session_id)
            return False
        finally:
            if owned_db:
                db.close()

    async def expire_session(self, session_id: str) -> bool:
        session = self.sessions.get(session_id)
        if session is None:
            return False
        state = None if session.is_sandbox else (
            "finished" if session.state == "finished" else "closed"
        )
        if not self.persist_session(session, state=state):
            return False
        for websocket in list(session.connections):
            try:
                await websocket.close(code=1001)
            except Exception:
                pass
        return await self.remove_session(session_id)

    async def close_all(self) -> None:
        for session_id in list(self.sessions):
            session = self.sessions[session_id]
            self.persist_session(
                session, state="finished" if session.state == "finished" else None
            )
            await self.remove_session(session_id)

    async def set_session_state(
        self, session_id: str, new_state: str, *, broadcast: bool = True
    ) -> bool:
        session = self.get_session(session_id)
        if not session or session == "404":
            return False

        await session.set_state(new_state, broadcast=broadcast)
        return True


session_manager = SessionManager()
