"""Test support for the company knowledge base: tiny files made in code, a fake extractor.

Every fixture file is built here (a .docx with python-docx, an .xlsx with
openpyxl, a PDF with PyMuPDF), so the tests need nothing on disk.
"""

from __future__ import annotations

import io
import json
from collections.abc import Callable
from datetime import date

import pytest
from pydantic_ai.messages import ModelMessage, ModelRequest, ModelResponse, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

import config
from company.extract_ai import set_extraction_model
from config import API_DIR

DEMO_DIR = API_DIR / "demo" / "company"


@pytest.fixture
def files_in_tmp(tmp_path, monkeypatch):
    """Store uploaded files under the test's temporary folder."""
    monkeypatch.setenv("STORAGE_DIR", str(tmp_path / "files"))
    config.get_settings.cache_clear()
    yield tmp_path / "files"
    monkeypatch.undo()
    config.get_settings.cache_clear()


def docx_bytes() -> bytes:
    """A Word file: a heading, a paragraph, a two-row table, then a closing paragraph."""
    import docx

    document = docx.Document()
    document.add_heading("Specification S-01 (made-up)", level=1)
    document.add_paragraph("Windows shall be aluminium framed to AS 2047.")
    table = document.add_table(rows=3, cols=3)
    for row, values in zip(
        table.rows,
        [("Type", "Frame", "Glazing"), ("WT-01", "Aluminium", "Laminated"), ("WT-02", "", "Float")],
        strict=True,
    ):
        for cell, value in zip(row.cells, values, strict=True):
            cell.text = value
    document.add_paragraph("End of section.")
    out = io.BytesIO()
    document.save(out)
    return out.getvalue()


def xlsx_bytes() -> bytes:
    """A workbook: "Windows" with a title row above its header, and "Suppliers"."""
    import openpyxl

    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Windows"
    sheet.append(["Preferred windows (made-up)"])
    sheet.append([])
    sheet.append(["Type", "Maker", "Width", "Checked"])
    sheet.append(["WT-01", "Northgate (made-up)", 1200.0, date(2025, 12, 1)])
    sheet.append([None, None, None, None])
    sheet.append(["WT-02", None, 2400, None])
    suppliers = workbook.create_sheet("Suppliers")
    suppliers.append(["Supplier", "Lead time"])
    suppliers.append(["Northgate (made-up)", 4])
    out = io.BytesIO()
    workbook.save(out)
    return out.getvalue()


def pdf_bytes(pages: list[list[str]], size: tuple[float, float] = (595, 842)) -> bytes:
    """A PDF with one page per list of lines."""
    import pymupdf

    doc = pymupdf.open()
    for lines in pages:
        page = doc.new_page(width=size[0], height=size[1])
        for n, line in enumerate(lines):
            page.insert_text((40, 60 + 16 * n), line, fontsize=10)
    data = doc.tobytes()
    doc.close()
    return data


def demo_file(name: str) -> bytes:
    """Return one made-up demo file, e.g. "office-qa-checklist.md"."""
    return (DEMO_DIR / name).read_bytes()


class FakeExtractor:
    """A `FunctionModel` standing in for the extraction model.

    `answer(prompt_lines, instructions)` returns {"entities": [...],
    "relations": [...]} for one batch; every batch's prompt is kept in
    `prompts` and the instructions in `instructions`.
    """

    def __init__(self, answer: Callable[[list[dict], str], dict]):
        self.answer = answer
        self.prompts: list[str] = []
        self.instructions: list[str] = []
        self.model = FunctionModel(self._respond, model_name="fake-extractor")

    def _respond(self, messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        prompt = ""
        for message in messages:
            if isinstance(message, ModelRequest):
                for part in message.parts:
                    if getattr(part, "part_kind", "") == "user-prompt":
                        prompt = str(part.content)
        self.prompts.append(prompt)
        self.instructions.append(info.instructions or "")
        body = prompt.split("<document>\n", 1)[1].rsplit("\n</document>", 1)[0]
        lines = [json.loads(row) for row in body.split("\n") if row.strip()]
        output = self.answer(lines, info.instructions or "")
        return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, output)])


@pytest.fixture
def fake_extractor():
    """Install a `FakeExtractor` (set `.answer`) for the test; removed afterwards."""
    extractor = FakeExtractor(lambda lines, instructions: {"entities": [], "relations": []})
    set_extraction_model(extractor.model)
    yield extractor
    set_extraction_model(None)


class FakeGrouper:
    """A `FunctionModel` standing in for the pattern grouping model.

    `answer(comments, patterns, instructions)` gets the batch's comment lines
    and the existing patterns (both parsed from the prompt's JSON) and
    returns {"problems": [...]}; every prompt is kept in `prompts`.
    """

    def __init__(self, answer: Callable[[list[dict], list[dict], str], dict]):
        self.answer = answer
        self.prompts: list[str] = []
        self.instructions: list[str] = []
        self.model = FunctionModel(self._respond, model_name="fake-grouper")

    def _respond(self, messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        prompt = ""
        for message in messages:
            if isinstance(message, ModelRequest):
                for part in message.parts:
                    if getattr(part, "part_kind", "") == "user-prompt":
                        prompt = str(part.content)
        self.prompts.append(prompt)
        self.instructions.append(info.instructions or "")

        def block(tag: str) -> list[dict]:
            body = prompt.split(f"<{tag}>\n", 1)[1].split(f"\n</{tag}>", 1)[0]
            return [json.loads(row) for row in body.split("\n") if row.strip()]

        output = self.answer(block("comments"), block("patterns"), info.instructions or "")
        return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, output)])


@pytest.fixture
def fake_grouper():
    """Install a `FakeGrouper` (set `.answer`) for the test; removed afterwards."""
    from company.patterns_ai import set_grouping_model

    grouper = FakeGrouper(lambda comments, patterns, instructions: {"problems": []})
    set_grouping_model(grouper.model)
    yield grouper
    set_grouping_model(None)
