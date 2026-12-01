"""Turn ``svtk`` commands and Python functions into GUI form descriptions.

The workbench never re-implements a workflow step. Every form is generated
from the same ``argparse`` parser the command line uses (or from a function
signature for ``svtk call``), and every run is the equivalent ``svtk`` command.
This keeps the GUI and CLI in lockstep: a new CLI option shows up in the GUI
automatically, and the command a user ran in the GUI can be copied into a
terminal or a SLURM script unchanged.

Nothing in this module imports Streamlit, so it is covered by ordinary tests.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import inspect
import shlex
from typing import Any, Callable, Iterable, Mapping, Sequence

TABLE_HINTS = ("df", "data", "frame", "table", "records", "stations", "events")
SKIP_FUNCTION_PARAMS = {"output_path", "outpath", "savecsv", "savefig", "showfig", "ax", "fig", "cfg", "config"}


@dataclass(frozen=True)
class FieldSpec:
    """One form field derived from an argparse action or function parameter.

    Parameters
    ----------
    dest
        Attribute name the value is stored under.
    option
        Command-line option string (``--input``) or ``None`` for positionals.
    label
        Human-readable label.
    help
        Help text shown under the widget.
    kind
        Widget kind: ``text``, ``path``, ``int``, ``float``, ``bool``,
        ``choice``, ``list``, ``repeat`` or ``table``.
    default
        Default value, or ``None``.
    required
        Whether the command fails without this value.
    choices
        Allowed values for ``choice`` fields.
    """

    dest: str
    option: str | None
    label: str
    help: str = ""
    kind: str = "text"
    default: Any = None
    required: bool = False
    choices: tuple[str, ...] = field(default_factory=tuple)


def command_tree(parser: argparse.ArgumentParser) -> dict[tuple[str, ...], argparse.ArgumentParser]:
    """Return every runnable (leaf) subcommand keyed by its command path.

    Parameters
    ----------
    parser
        Root ``svtk`` parser from :func:`spatial_vtk.cli.build_parser`.

    Returns
    -------
    dict
        Mapping such as ``("metrics", "plan") -> ArgumentParser``.
    """

    out: dict[tuple[str, ...], argparse.ArgumentParser] = {}

    def walk(current: argparse.ArgumentParser, path: tuple[str, ...]) -> None:
        sub_actions = [action for action in current._actions if isinstance(action, argparse._SubParsersAction)]
        if not sub_actions:
            if path:
                out[path] = current
            return
        for action in sub_actions:
            for name, child in action.choices.items():
                walk(child, (*path, name))

    walk(parser, ())
    return out


def command_help(parser: argparse.ArgumentParser) -> str:
    """Return the one-line help registered for a subcommand parser."""

    return (parser.description or "").strip()


def subcommand_help_map(parser: argparse.ArgumentParser) -> dict[tuple[str, ...], str]:
    """Map each command path to the short ``help=`` text given in the CLI."""

    out: dict[tuple[str, ...], str] = {}

    def walk(current: argparse.ArgumentParser, path: tuple[str, ...]) -> None:
        for action in current._actions:
            if isinstance(action, argparse._SubParsersAction):
                helps = {choice.dest: choice.help or "" for choice in action._choices_actions}
                for name, child in action.choices.items():
                    out[(*path, name)] = helps.get(name, "")
                    walk(child, (*path, name))

    walk(parser, ())
    return out


def fields_for_parser(parser: argparse.ArgumentParser) -> list[FieldSpec]:
    """Describe the options of one leaf subcommand as form fields.

    Parameters
    ----------
    parser
        Leaf subcommand parser.

    Returns
    -------
    list of FieldSpec
        Fields in CLI order, required fields first.
    """

    fields: list[FieldSpec] = []
    for action in parser._actions:
        if isinstance(action, (argparse._HelpAction, argparse._SubParsersAction)) or action.dest == argparse.SUPPRESS:
            continue
        option = _long_option(action)
        label = (option or action.dest).lstrip("-").replace("-", " ").replace("_", " ").capitalize()
        help_text = "" if action.help in (None, argparse.SUPPRESS) else str(action.help)
        required = bool(getattr(action, "required", False)) or option is None and action.nargs not in ("?", "*")
        if isinstance(action, (argparse._StoreTrueAction, argparse._StoreFalseAction)):
            kind, default = "bool", bool(action.default)
        elif isinstance(action, argparse._AppendAction):
            kind, default = "repeat", None
        elif action.choices:
            kind, default = "choice", action.default
        elif action.nargs in ("*", "+") or (isinstance(action.nargs, int) and action.nargs > 1):
            kind, default = "list", action.default
        elif action.type is int:
            kind, default = "int", action.default
        elif action.type is float:
            kind, default = "float", action.default
        elif _looks_like_path(action.dest, help_text):
            kind, default = "path", action.default
        else:
            kind, default = "text", action.default
        if isinstance(default, (tuple, list)) and not default:
            default = None
        fields.append(
            FieldSpec(
                dest=action.dest,
                option=option,
                label=label,
                help=help_text,
                kind=kind,
                default=default,
                required=required,
                choices=tuple(str(choice) for choice in (action.choices or ())),
            )
        )
    return sorted(fields, key=lambda item: (not item.required, fields.index(item)))


def build_argv(command_path: Sequence[str], fields: Iterable[FieldSpec], values: Mapping[str, Any]) -> list[str]:
    """Build the ``svtk`` argument list for one form submission.

    Parameters
    ----------
    command_path
        Subcommand path, for example ``("metrics", "plan")``.
    fields
        Field descriptions from :func:`fields_for_parser`.
    values
        Values keyed by ``FieldSpec.dest``. Empty strings, ``None``, empty
        lists and values equal to an optional field's default are omitted.

    Returns
    -------
    list of str
        Arguments after the ``svtk`` program name.

    Raises
    ------
    ValueError
        If a required field has no value.
    """

    argv = [str(part) for part in command_path]
    positionals: list[str] = []
    missing: list[str] = []
    for spec in fields:
        value = values.get(spec.dest)
        if _is_empty(value) or (spec.kind == "bool" and not value):
            if spec.required and spec.kind != "bool":
                missing.append(spec.label)
            continue
        if not spec.required and spec.kind != "bool" and spec.default is not None and _same_value(value, spec.default):
            continue
        if spec.option is None:
            positionals.extend(_as_items(value) if spec.kind == "list" else [str(value)])
        elif spec.kind == "bool":
            argv.append(spec.option)
        elif spec.kind == "repeat":
            for item in _as_items(value):
                argv.extend([spec.option, item])
        elif spec.kind == "list":
            argv.append(spec.option)
            argv.extend(_as_items(value))
        else:
            argv.extend([spec.option, _format_scalar(value)])
    if missing:
        raise ValueError("Fill in the required fields: " + ", ".join(missing))
    return argv + positionals


def format_command(argv: Sequence[str], program: str = "svtk") -> str:
    """Return a shell-safe command line a user can paste into a terminal."""

    return shlex.join([program, *[str(item) for item in argv]])


def fields_for_function(function: Callable[..., Any]) -> list[FieldSpec]:
    """Describe a Python function's keyword arguments for ``svtk call``.

    DataFrame-like parameters become ``table`` fields (a CSV/parquet path sent
    with ``--table``); every other parameter becomes a YAML-parsed value sent
    with ``--kwargs``.

    Parameters
    ----------
    function
        Public Spatial-VTK function.

    Returns
    -------
    list of FieldSpec
        One field per supported parameter.
    """

    fields: list[FieldSpec] = []
    for name, param in inspect.signature(function).parameters.items():
        if param.kind in (param.VAR_POSITIONAL, param.VAR_KEYWORD) or name in SKIP_FUNCTION_PARAMS:
            continue
        annotation = str(param.annotation)
        is_table = "DataFrame" in annotation or name in TABLE_HINTS or name.endswith("_df")
        required = param.default is inspect.Parameter.empty
        default = None if required else param.default
        if is_table:
            kind = "table"
        elif isinstance(default, bool) or annotation in {"bool", "<class 'bool'>"}:
            kind = "bool"
        elif isinstance(default, int) and not isinstance(default, bool):
            kind = "int"
        elif isinstance(default, float):
            kind = "float"
        elif _looks_like_path(name, ""):
            kind = "path"
        else:
            kind = "text"
        fields.append(FieldSpec(dest=name, option=None, label=name.replace("_", " ").capitalize(), help=annotation if annotation != "<class 'inspect._empty'>" else "", kind=kind, default=default, required=required))
    return fields


def build_call_argv(function_path: str, fields: Iterable[FieldSpec], values: Mapping[str, Any], *, output: str | None = None) -> list[str]:
    """Build an ``svtk call`` argument list for a function form.

    Parameters
    ----------
    function_path
        Import path of the function.
    fields
        Fields from :func:`fields_for_function`.
    values
        Values keyed by parameter name.
    output
        Optional output path for the returned table.

    Returns
    -------
    list of str
        Arguments after the ``svtk`` program name.
    """

    argv = ["call", function_path]
    kwargs: list[str] = []
    missing: list[str] = []
    for spec in fields:
        value = values.get(spec.dest)
        if _is_empty(value):
            if spec.required:
                missing.append(spec.label)
            continue
        if not spec.required and spec.default is not None and _same_value(value, spec.default):
            continue
        if spec.kind == "table":
            argv.extend(["--table", f"{spec.dest}={value}"])
        else:
            kwargs.append(f"{spec.dest}={_format_scalar(value)}")
    if missing:
        raise ValueError("Fill in the required fields: " + ", ".join(missing))
    if kwargs:
        argv.append("--kwargs")
        argv.extend(kwargs)
    if output:
        argv.extend(["--output", str(output)])
    return argv


def _long_option(action: argparse.Action) -> str | None:
    """Return the longest option string of an action, or ``None``."""

    if not action.option_strings:
        return None
    return max(action.option_strings, key=len)


def _looks_like_path(name: str, help_text: str) -> bool:
    """Guess whether a field holds a file or folder path."""

    if name.endswith(("_mode", "_format", "_col", "_column", "_name", "_label")) or name in {"format", "mode"}:
        return False
    lowered = f"{name} {help_text}".lower()
    tokens = ("path", "dir", "file", "root", "csv", "parquet", "manifest", "inventory", "output", "input", "geojson", "yaml", "config", "table", "summary")
    return any(token in lowered for token in tokens)


def _is_empty(value: Any) -> bool:
    """Return whether a form value should be treated as not given."""

    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, (list, tuple, set)):
        return not any(str(item).strip() for item in value)
    return False


def _same_value(value: Any, default: Any) -> bool:
    """Compare a form value with a parser default, tolerating str/number forms."""

    try:
        return str(value).strip() == str(default).strip()
    except Exception:
        return False


def _as_items(value: Any) -> list[str]:
    """Split list-field input (a list, or text separated by newlines/commas)."""

    if isinstance(value, (list, tuple, set)):
        items = [str(item) for item in value]
    else:
        text = str(value).replace("\r", "\n")
        items = [part for line in text.split("\n") for part in (line.split(",") if "=" not in line else [line])]
    return [item.strip() for item in items if item.strip()]


def _format_scalar(value: Any) -> str:
    """Format one scalar value for the command line."""

    if isinstance(value, float) and value.is_integer():
        return str(value)
    return str(value).strip()


__all__ = [
    "FieldSpec",
    "build_argv",
    "build_call_argv",
    "command_help",
    "command_tree",
    "fields_for_function",
    "fields_for_parser",
    "format_command",
    "subcommand_help_map",
]
