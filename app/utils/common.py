"""Utility functions for code formatting and other utilities."""

import re
from typing import Any, Protocol

from sqlalchemy.orm import Mapped

#: Placeholder shown in the "Original Function" panel when the model function
#: does not exist in the functions DB. This happens when the predicted binary
#: is not the (or not the same as) the binary used during model training, so
#: the function simply has no stored original tokens to compare against.
MODEL_FUNCTION_NOT_FOUND_PLACEHOLDER = "Model function not found (binary was not used during training)"


class _FunctionLike(Protocol):
    """Structural type for objects with the BinaryFunction fields we need."""

    # ``Mapped[str]`` matches the SQLAlchemy column typing used by the
    # ``BinaryFunction`` ORM model (see ``app/database/models.py``).
    function_name: Mapped[str]
    entrypoint: Mapped[str]
    raw_code: Mapped[str]


def binary_function_to_dict(bf: _FunctionLike) -> dict[str, Any]:
    """Convert a ``BinaryFunction`` ORM object to the dict format expected by
    the pipeline steps and analysis services.

    Args:
        bf: The BinaryFunction record to convert.

    Returns:
        Dictionary with keys ``functionName``, ``lowAddress``, ``tokenList``,
        and ``raw_code``.

    """
    return {
        "functionName": bf.function_name,
        "lowAddress": bf.entrypoint,
        "tokenList": bf.raw_code.split(),
        "raw_code": bf.raw_code,
    }


def format_full_function_code(tokens: list[str]) -> str:
    """Format the full decompiled function body from tokens into readable code.

    Uses format_code from this module for proper indentation and formatting.

    Args:
        tokens: Token list from decompiled function.

    Returns:
        Formatted function code as a multi-line string.

    """
    if not tokens:
        return ""

    code_text = " ".join(str(t) for t in tokens)
    code_text = re.sub(r"\s+", " ", code_text).strip()

    return format_code(code_text)


def functions_to_dicts(functions: list[Any]) -> list[dict[str, Any]]:
    """Convert ORM Function objects to dictionaries for the scanner.

    Args:
        functions: List of Function ORM objects.

    Returns:
        List of function dictionaries compatible with scan_functions().

    """
    result: list[dict[str, Any]] = []
    for func in functions:
        # ORM objects have attributes; convert to dict format expected by scanner
        func_dict: dict[str, Any] = {
            "functionName": func.function_name,
            "lowAddress": func.entrypoint,
            "tokenList": func.tokens.split() if func.tokens else [],
        }
        result.append(func_dict)
    return result


def _strip_comments(code: str) -> str:
    """Remove C-style comments while preserving string and char literals.

    A single left-to-right pass tracks the scanner state (normal code, line
    comment, block comment, double-quoted string, single-quoted char literal,
    including backslash escapes) so that ``//`` and ``/* */`` sequences inside
    string literals are kept verbatim. Removed comments are replaced with a
    single space to keep adjacent tokens separated.

    Args:
        code: Source code that may contain comments and string literals.

    Returns:
        The code with all comments removed.

    """
    out: list[str] = []
    i = 0
    n = len(code)
    while i < n:
        ch = code[i]
        if ch == '"' or ch == "'":
            quote = ch
            start = i
            i += 1
            while i < n and code[i] != quote:
                if code[i] == "\\":
                    i += 1
                i += 1
            i += 1
            out.append(code[start:i])
        elif ch == "/" and i + 1 < n and code[i + 1] == "/":
            while i < n and code[i] != "\n":
                i += 1
            out.append(" ")
        elif ch == "/" and i + 1 < n and code[i + 1] == "*":
            i += 2
            while i < n and code[i] != "*":
                i += 1
            if i + 1 < n and code[i + 1] == "/":
                i += 2
            else:
                i = n
            out.append(" ")
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def format_code(code: str) -> str:
    """Format Ghidra C code: removes comments and enforces proper indentation.

    Returns raw, unescaped code. HTML escaping is handled by Jinja2 auto-escaping
    when rendered in templates, and JSON responses remain clean for API consumers.

    Args:
        code: The Ghidra C code to format.

    Returns:
        The formatted, unescaped C code string.

    """

    # Remove comments with a string-literal-aware scanner so that "//" and
    # "/* */" sequences inside string literals are preserved verbatim.
    code = _strip_comments(code)

    # Find the first '{' that is outside of string/char literals.
    # Comments were already removed above, so only literals need handling.
    # ``open_quote`` records the quote that opened the current literal (" or ')
    # so that an escaped or mismatched quote cannot desynchronize the scan.
    opening_brace_pos = -1
    open_quote: str | None = None
    escaped = False
    for idx, ch in enumerate(code):
        if open_quote is not None:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == open_quote:
                open_quote = None
        elif ch == '"' or ch == "'":
            open_quote = ch
        elif ch == "{":
            opening_brace_pos = idx
            break

    if opening_brace_pos == -1:
        return code.strip()

    function_signature = " ".join(code[:opening_brace_pos].strip().split())

    # Find the matching closing brace by tracking brace depth from the body.
    # Braces inside string/char literals are ignored (``open_quote`` tracks the
    # literal's opening quote, ``escaped`` handles backslash escapes).
    body_start = opening_brace_pos + 1
    depth = 1
    open_quote = None
    escaped = False
    end_pos = -1
    for idx in range(body_start, len(code)):
        ch = code[idx]
        if open_quote is not None:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == open_quote:
                open_quote = None
        elif ch == '"' or ch == "'":
            open_quote = ch
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                end_pos = idx
                break

    # No matching closing brace — fall back to original behavior.
    function_body = code[body_start:] if end_pos == -1 else code[body_start:end_pos]

    function_body = function_body.replace(" ( ", "(").replace(" ) ", ")")
    function_body = function_body.replace(" ;", ";")

    tokens: list[str] = []
    current_token = ""
    i = 0
    while i < len(function_body):
        char = function_body[i]
        if char in "{}();":
            if current_token.strip():
                tokens.append(current_token.strip())
            tokens.append(char)
            current_token = ""
        elif char == '"':
            if current_token.strip():
                tokens.append(current_token.strip())
            start = i
            i += 1
            while i < len(function_body) and function_body[i] != '"':
                if function_body[i] == "\\":
                    i += 1
                i += 1
            tokens.append(function_body[start : i + 1])
            current_token = ""
            i += 1
            continue
        elif char == "'":
            if current_token.strip():
                tokens.append(current_token.strip())
            start = i
            i += 1
            while i < len(function_body) and function_body[i] != "'":
                if function_body[i] == "\\":
                    i += 1
                i += 1
            tokens.append(function_body[start : i + 1])
            current_token = ""
            i += 1
            continue
        else:
            current_token += char
        i += 1

    if current_token.strip():
        tokens.append(current_token.strip())

    indent_level = 1

    final_output = [function_signature, "{"]

    current_line = "    " * indent_level

    for token in tokens:
        if token == "{":
            final_output.append(current_line.rstrip() + " {")
            indent_level += 1
            current_line = "    " * indent_level
        elif token == "}":
            if current_line.strip():
                final_output.append(current_line.rstrip())
            indent_level = max(0, indent_level - 1)
            current_line = ("    " * indent_level) + "}"
            final_output.append(current_line)
            current_line = "    " * indent_level
        elif token == ";":
            final_output.append(current_line.rstrip() + token)
            current_line = "    " * indent_level
        elif token == "(":
            current_line += token
        elif token == ")":
            current_line = current_line.rstrip() + token + " "
        else:
            current_line += token + " "

    if current_line.strip() and current_line.strip() != "}":
        final_output.append(current_line.rstrip())

    # Count braces from the token stream rather than the rendered lines so
    # that "{" / "}" characters inside string literals do not fool the
    # balancing pass (string literals are single tokens here). The leading
    # "1" accounts for the function's own opening brace, which is emitted in
    # final_output but is not part of the body tokens.
    open_braces = 1 + tokens.count("{")
    close_braces = tokens.count("}")
    while close_braces < open_braces:
        final_output.append("}")
        close_braces += 1

    result = "\n".join(line for line in final_output if line.strip())
    return result


def build_prediction_details_response(
    task_name: str,
    model_name: str,
    function_name: str,
    model_tokens: str,
    prediction_tokens: str,
    confidence: float | None = None,
) -> dict[str, Any]:
    """Build a standardized prediction details response.

    This function creates a consistent response structure for prediction details
    that can be used by both API and web endpoints.

    Args:
        task_name: Name of the task.
        model_name: Name of the model.
        function_name: Name of the function.
        model_tokens: Formatted model tokens.
        prediction_tokens: Formatted prediction tokens.
        confidence: The function's model confidence (0-100 percentage), or None
            when confidence was not captured (legacy rows surface as "—").

    Returns:
        Dictionary containing prediction details.

    """
    return {
        "task_name": task_name,
        "model_name": model_name,
        "function_name": function_name,
        "model_tokens": model_tokens,
        "prediction_tokens": prediction_tokens,
        "confidence": confidence,
    }
