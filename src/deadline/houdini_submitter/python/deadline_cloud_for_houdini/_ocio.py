# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.

"""Carry the Houdini session's OpenColorIO configuration with the job."""

from __future__ import annotations

import logging
import os
from pathlib import Path, PureWindowsPath
import re
from typing import Any

from deadline.client.exceptions import DeadlineOperationError
from deadline.client.job_bundle.submission import AssetReferences


OCIO_CONFIG_PARAMETER = "OCIOConfigFile"
_OCIO_URI_PREFIX = "ocio://"
_CONTEXT_VARIABLE = re.compile(r"\$\{\w+\}|\$\w+|%\w+%")
_LOG = logging.getLogger(__name__)


def session_ocio_config() -> str:
    """Read OCIO from Houdini's process and make file paths absolute."""
    value = os.environ.get("OCIO", "")
    return os.path.abspath(value) if is_ocio_file(value) else value


def is_ocio_file(value: str) -> bool:
    """Return whether OCIO refers to a file to be attached."""
    return bool(value) and not value.startswith(_OCIO_URI_PREFIX)


def add_ocio_job_environment(job_template: dict[str, Any], value: str) -> None:
    """Set OCIO before the job's other environments or steps start."""
    if not value:
        return

    ocio_value = value
    if is_ocio_file(value):
        job_template.setdefault("parameterDefinitions", []).append(
            {
                "name": OCIO_CONFIG_PARAMETER,
                "type": "PATH",
                "objectType": "FILE",
                "dataFlow": "IN",
                "default": "",
                "userInterface": {"control": "HIDDEN"},
            }
        )
        ocio_value = "{{Param." + OCIO_CONFIG_PARAMETER + "}}"

    job_template.setdefault("jobEnvironments", []).insert(
        0, {"name": "Set OpenColorIO Configuration", "variables": {"OCIO": ocio_value}}
    )


def with_ocio_assets(asset_references: AssetReferences, value: str) -> AssetReferences:
    """Add the config file and its portable search paths to the job's input assets."""
    if not is_ocio_file(value):
        return asset_references

    config_path = Path(value)
    if not config_path.is_file():
        raise DeadlineOperationError(f"OCIO config file does not exist: {config_path}")

    # Houdini ships this module. Import it only for file-based OCIO configurations.
    try:
        import PyOpenColorIO as ocio
    except ImportError as exc:
        raise DeadlineOperationError(
            "Houdini's PyOpenColorIO module is required to attach an OCIO config file."
        ) from exc

    try:
        config = ocio.Config.CreateFromFile(str(config_path))
    except ocio.Exception as exc:
        raise DeadlineOperationError(f"Could not read OCIO config {config_path}: {exc}") from exc

    config_directory = config_path.parent.resolve()
    directories: set[str] = set()
    for path in config.getSearchPaths():
        if not path:
            continue
        if PureWindowsPath(path).anchor or _CONTEXT_VARIABLE.search(path):
            _LOG.warning(
                "OCIO search path %r is absolute or uses a context variable. "
                "Use a relative LUT directory for portable job attachments.",
                path,
            )
            continue

        directory = Path(os.path.normpath(config_path.parent / path))
        if config_directory.is_relative_to(directory.resolve()):
            _LOG.warning(
                "OCIO search path %r includes the directory containing the config. "
                "Use a dedicated LUT directory or attach the required files individually.",
                path,
            )
            continue
        if not directory.is_dir():
            _LOG.warning("OCIO search directory does not exist: %s", directory)
            continue
        directories.add(str(directory))

    return asset_references.union(
        AssetReferences(input_filenames={str(config_path)}, input_directories=directories)
    )
