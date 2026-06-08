"""Structural validation test for the analysis notebook.

Loads ``notebooks/analysis.ipynb`` with nbformat and calls nbformat.validate
to verify the notebook is structurally valid JSON conforming to nbformat v4.
The notebook is NOT executed -- this test is network-free and fast.
"""

from __future__ import annotations

from pathlib import Path

import nbformat
import pytest

# Path to the notebook relative to the recipe root.
_NOTEBOOK_PATH = Path(__file__).parent.parent / "notebooks" / "analysis.ipynb"


@pytest.mark.unit
def test_notebook_file_exists() -> None:
    """The analysis notebook file must be present on disk."""
    assert _NOTEBOOK_PATH.exists(), f"Notebook not found at {_NOTEBOOK_PATH}"


@pytest.mark.unit
def test_notebook_is_valid_nbformat_v4() -> None:
    """The notebook must be valid nbformat v4 JSON."""
    # Arrange
    with _NOTEBOOK_PATH.open(encoding="utf-8") as fh:
        nb = nbformat.read(fh, as_version=4)

    # Act / Assert -- raises nbformat.ValidationError on structural problems
    nbformat.validate(nb)


@pytest.mark.unit
def test_notebook_has_at_least_one_code_cell() -> None:
    """The notebook must contain at least one code cell."""
    with _NOTEBOOK_PATH.open(encoding="utf-8") as fh:
        nb = nbformat.read(fh, as_version=4)

    code_cells = [c for c in nb.cells if c.cell_type == "code"]
    assert len(code_cells) >= 1, "Notebook must have at least one code cell"


@pytest.mark.unit
def test_notebook_has_at_least_one_markdown_cell() -> None:
    """The notebook must contain at least one markdown cell."""
    with _NOTEBOOK_PATH.open(encoding="utf-8") as fh:
        nb = nbformat.read(fh, as_version=4)

    md_cells = [c for c in nb.cells if c.cell_type == "markdown"]
    assert len(md_cells) >= 1, "Notebook must have at least one markdown cell"
