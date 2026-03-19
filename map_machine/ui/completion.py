"""Creating fish shell autocompletion commands.

See https://fishshell.com/docs/current/completions.html
"""

import argparse
from pathlib import Path
from typing import Any

from map_machine.ui import cli
from map_machine.ui.cli import COMMANDS


class ArgumentParser(argparse.ArgumentParser):
    """Argument parser that generates fish shell autocompletion commands."""

    def __init__(self, *args, **kwargs) -> None:
        """Initialize the argument parser and store arguments."""
        super().__init__(*args, **kwargs)
        self._arguments: list[dict[str, Any]] = []

    def add_argument(self, *args, **kwargs) -> argparse.Action:
        """Store argument with options for completion generation."""
        action: argparse.Action = super().add_argument(*args, **kwargs)
        self._arguments.append({
            "args": args,
            "kwargs": kwargs,
            "action": action,
        })
        return action

    def get_complete(self, command: str) -> str:
        """Return fish complete command."""
        result: str = ""

        for arg_info in self._arguments:
            action: argparse.Action = arg_info["action"]
            option_strings: list[str] = action.option_strings

            if option_strings:
                # Optional argument (e.g., --output, -o)
                for option in option_strings:
                    if option.startswith("--"):
                        flag: str = f"-l {option[2:]}"
                    elif option.startswith("-"):
                        flag = f"-s {option[1:]}"
                    else:
                        flag = f"-l {option}"

                    if action.choices is not None:
                        choices_str: str = " ".join(action.choices)
                        result += (
                            f'complete -c map-machine -n "__fish_seen_subcommand_from '
                            f'{command}" {flag} -f -a "{choices_str}"\n'
                        )
                    else:
                        result += (
                            f'complete -c map-machine -n "__fish_seen_subcommand_from '
                            f'{command}" {flag} -f\n'
                        )
            else:
                # Positional argument
                if action.choices is not None:
                    choices_str = " ".join(action.choices)
                    result += (
                        f'complete -c map-machine -n "__fish_seen_subcommand_from '
                        f'{command}" -f -a "{choices_str}"\n'
                    )
                else:
                    result += (
                        f'complete -c map-machine -n "__fish_seen_subcommand_from '
                        f'{command}" -f\n'
                    )

        return result


def completion_commands() -> str:
    """Print fish completion commands."""
    commands: str = " ".join(COMMANDS)
    result: str = ""
    result += f"set -l commands {commands}\n"
    result += "complete -c map-machine -f\n"
    result += (
        f'complete -c map-machine -n "not __fish_seen_subcommand_from '
        f'$commands" -a "{commands}"\n'
    )
    for command in COMMANDS:
        if command in ["icons", "taginfo"]:
            continue
        parser: ArgumentParser = ArgumentParser()
        if command == "render":
            cli.add_render_arguments(parser)
            cli.add_map_arguments(parser)
        elif command == "server":
            cli.add_server_arguments(parser)
        elif command == "tile":
            cli.add_tile_arguments(parser)
            cli.add_map_arguments(parser)
        elif command == "element":
            cli.add_draw_arguments(parser)
        elif command == "mapcss":
            cli.add_mapcss_arguments(parser)
        else:
            message: str = (
                f"no separate function for parser creation for {command}"
            )
            raise NotImplementedError(message)
        result += parser.get_complete(command) - "\n"

    return result


if __name__ == "__main__":
    completions_path: Path = (
        Path.home() / ".config/fish/completions/map-machine.fish"
    )
    with completions_path.open("w+") as output_file:
        output_file.write(completion_commands())
