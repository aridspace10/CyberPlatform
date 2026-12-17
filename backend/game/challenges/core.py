"""Shared challenge data and evaluation context."""

import random
import re
from dataclasses import dataclass
from typing import Callable, Protocol

from ..filenode import FileNode
from ..ShellState import CommandRun, ShellState


@dataclass(frozen=True)
class Observation:
    shell: ShellState
    stdout: list[str]


class Goal(Protocol):
    def accepts(self, observation: Observation) -> bool: ...


@dataclass(frozen=True)
class OutputGoal:
    command: str
    inode_ids: tuple[int, ...]
    expected_stdout: tuple[str, ...]
    solution: str

    def accepts(self, observation: Observation) -> bool:
        return self.accepts_runs(observation.shell.command_runs, observation.stdout)

    def accepts_runs(self, runs: list[CommandRun], stdout: list[str]) -> bool:
        if tuple(stdout) != self.expected_stdout:
            return False
        return any(
            run.command == self.command
            and run.inode_ids == self.inode_ids
            and run.output == self.expected_stdout
            for run in runs
        )


@dataclass(frozen=True)
class FileContentGoal:
    """Require an existing file to have the requested final contents."""

    path: str
    inode_id: int
    expected_lines: tuple[str, ...]

    def accepts(self, observation: Observation) -> bool:
        return self.matches(observation.shell)

    def matches(self, shell: ShellState) -> bool:
        node = shell.fs.resolve(self.path)
        return (
            isinstance(node, FileNode)
            and node.inode.id == self.inode_id
            and tuple(node.get_data()) == self.expected_lines
        )


@dataclass(frozen=True)
class Challenge:
    id: str
    command: str
    mode: str
    variant: str
    prompt: str
    example: str
    goal: Goal

    def public_data(
        self, *, show_command: bool = True, show_example: bool = True
    ) -> dict:
        prompt = self.prompt if show_command else self._task_prompt()
        question = {
            "id": self.id,
            "prompt": prompt,
        }
        if show_command:
            question.update(command=self.command, mode=self.mode)
        if show_command and show_example:
            question["example"] = self.example
        return question

    def _task_prompt(self) -> str:
        """Keep the playable request while removing command and flag hints."""
        prompt = self.prompt
        if self.command == "pwd":
            return prompt.replace("run pwd to print", "print")
        if self.command == "cd":
            return prompt.replace(
                "use a relative cd path", "use a relative path"
            ).replace("Use cd so", "Change directories so")
        if self.command == "sed":
            if prompt.startswith("Use sed's ") and " feature on " in prompt:
                tasks = {
                    "global": "Replace every matching occurrence",
                    "occurrence": "Replace only the second matching occurrence",
                    "print_substitution": "Replace text and print only changed lines",
                    "quiet": "Print only the second line",
                    "expression_option": "Replace text with an explicit expression",
                    "script_file": "Apply the provided script file",
                    "in_place": "Replace matching text directly in the file",
                    "address_line": "Replace matching text only on the second line",
                    "address_regex": "Replace text only on lines containing TARGET",
                    "address_last": "Replace matching text only on the last line",
                    "range": "Replace matching text only on lines two and three",
                    "negated_address": "Replace text on every line except the first",
                    "delete": "Delete the second line",
                    "print": "Print the full file with the second line repeated",
                    "multiple_expressions": "Apply two replacements in sequence",
                    "custom_delimiter": "Replace text with an alternate delimiter",
                    "regex_substitution": "Replace text using a regular expression",
                }
                target = prompt.split(". ", 1)[1]
                path = prompt.partition(" feature on ")[2].split(". ", 1)[0]
                return f"{tasks[self.mode]} in {path}. {target}"
            prompt = re.sub(
                r"Use sed's (.+?) feature on", r"Use the \1 feature on", prompt
            )
            prompt = re.sub(r"Use sed's I flag to (\w)", lambda m: m[1].upper(), prompt)
        pattern = rf"\b([Uu])se {re.escape(self.command)}(?: -[\w.]+)? to (\w)"
        prompt = re.sub(
            pattern, lambda m: m[2].upper() if m[1] == "U" else m[2], prompt
        )
        prompt = re.sub(
            rf" using {re.escape(self.command)}(?:'s recursive option)?", "", prompt
        )
        return re.sub(
            r"supply the pattern with -e", "supply an explicit pattern", prompt,
            flags=re.I,
        )


class BasePack:
    command: str
    root: str
    variants: tuple[str, ...]

    def __init__(self, shell: ShellState, round_number: int, rng: random.Random):
        self.shell = shell
        self.round_number = round_number
        self.rng = rng
        self._answers: dict[str, dict] = {}

    def prepare(self) -> None:
        self.shell.fs.add_directory(self.root)

    def token_hex(self, byte_count: int) -> str:
        return self.rng.randbytes(byte_count).hex()

    def _challenge_from_answer(
        self,
        question: dict,
        variant: str,
        goal_factory: Callable[[dict], Goal],
    ) -> Challenge:
        return Challenge(
            id=question["id"],
            command=question["command"],
            mode=question["mode"],
            variant=variant,
            prompt=question["prompt"],
            example=question["example"],
            goal=goal_factory(self._answers[question["id"]]),
        )


class OutputPack(BasePack):
    def _output_challenge(
        self,
        index: int,
        mode: str,
        variant: str,
        prompt: str,
        example: str,
        solution: str,
        inode_ids: tuple[int, ...],
        expected_stdout: list[str],
    ) -> Challenge:
        return Challenge(
            id=f"{self.round_number}-{index}",
            command=self.command,
            mode=mode,
            variant=variant,
            prompt=prompt,
            example=example,
            goal=OutputGoal(self.command, inode_ids, tuple(expected_stdout), solution),
        )
