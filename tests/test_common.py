"""Unit tests for common utility functions."""

from typing import Any

from app.utils.common import binary_function_to_dict, build_prediction_details_response, format_code


class TestFormatCode:
    """Tests for format_code function."""

    def test_format_simple_function(self):
        """Test formatting a simple C function."""
        code = "int main() { return 0; }"
        result = format_code(code)
        assert "int main()" in result
        assert "return 0" in result
        assert ";" in result
        assert "{" in result
        assert "}" in result

    def test_format_function_with_body(self):
        """Test formatting a function with multiple statements."""
        code = "void func() { int x = 1; int y = 2; return; }"
        result = format_code(code)
        assert "void func()" in result
        assert "int x = 1" in result
        assert "int y = 2" in result
        assert "return" in result

    def test_format_empty_function(self):
        """Test formatting an empty function."""
        code = "void empty() { }"
        result = format_code(code)
        assert "void empty()" in result

    def test_format_function_with_nested_braces(self):
        """Test formatting a function with nested braces."""
        code = "void func() { if (1) { return; } }"
        result = format_code(code)
        assert "void func()" in result
        assert "if (1)" in result
        assert "return" in result

    def test_format_function_with_semicolons(self):
        """Test that semicolons are properly formatted."""
        code = "void func() { int a; int b; }"
        result = format_code(code)
        # Check that semicolons are present (with possible space before them)
        assert "int a" in result and ";" in result
        assert "int b" in result and ";" in result

    def test_format_preserves_function_signature(self):
        """Test that function signature is preserved."""
        code = "int add(int a, int b) { return a + b; }"
        result = format_code(code)
        assert "int add(int a, int b)" in result
        assert "return a + b" in result

    def test_format_code_string_with_braces(self):
        """Braces inside string literals must not affect brace-depth tracking."""
        code = 'void f() { char *s = "{ not a brace }"; int x = 1; }'
        result = format_code(code)
        # The string literal is preserved verbatim.
        assert "{ not a brace }" in result
        # The function body is still well-formed and closed.
        assert "int x = 1" in result
        assert result.count("{") == result.count("}")

    def test_format_code_escaped_quote_in_string(self):
        """Escaped quotes inside string literals must not break string parsing."""
        code = 'void f() { char *s = "say \\"hi\\""; return; }'
        result = format_code(code)
        assert 'say \\"hi\\"' in result
        assert "return" in result

    def test_format_code_missing_closing_brace(self):
        """A missing closing brace must fall back and still balance the output."""
        code = "void f() { int x = 1; if (x) { return; }"
        result = format_code(code)
        # The formatter must emit a balanced result.
        assert result.count("{") == result.count("}")
        assert "int x = 1" in result


def _brace_balanced(text: str) -> bool:
    """Check brace balance ignoring braces inside string/char literals.

    A naive ``text.count("{") == text.count("}")`` is wrong when a string
    literal contains unbalanced braces, so this strips the contents of
    string/char literals (with escape handling) before counting.
    """
    depth = 0
    open_quote: str | None = None
    escaped = False
    for ch in text:
        if open_quote is not None:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == open_quote:
                open_quote = None
        elif ch in "\"'":
            open_quote = ch
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
    return depth == 0 and open_quote is None


class TestFormatCodeStringLiterals:
    """Regression tests for comment stripping / tokenizing inside string literals.

    Covers the bugs documented in BUG_FINDINGS.md:
    - comment-stripping regexes corrupted ``//`` and ``/* */`` inside strings
    - the tokenizer dropped every token preceding a string literal
    - brace matching desynchronized on escaped quotes (``\\"``)
    """

    def test_url_string_preserved(self):
        """A URL inside a string literal must survive comment stripping."""
        code = 'int main() { char* url = "http://example.com"; if (x) { return 1; } return 0; }'
        result = format_code(code)
        # The full URL must be preserved verbatim.
        assert '"http://example.com"' in result
        # The rest of the body must not be truncated.
        assert "if (x)" in result
        assert "return 1" in result
        assert "return 0" in result

    def test_block_comment_sequence_in_string_preserved(self):
        """A /* */ sequence inside a string literal must not be stripped."""
        code = 'void f() { char *s = "a/*b*/c"; int x = 1; }'
        result = format_code(code)
        assert '"a/*b*/c"' in result
        assert "int x = 1" in result

    def test_double_slash_path_in_string_preserved(self):
        """A Windows-style path with // inside a string must survive."""
        code = 'void f() { const char* p = "C://dir//file.txt"; return; }'
        result = format_code(code)
        assert '"C://dir//file.txt"' in result
        assert "return" in result

    def test_real_comments_still_removed(self):
        """Comments outside string literals must still be stripped."""
        code = "void f() { int x = 1; /* block */ int y = 2; } // line comment"
        result = format_code(code)
        assert "block" not in result
        assert "line comment" not in result
        assert "int x = 1" in result
        assert "int y = 2" in result

    def test_braces_in_string_do_not_affect_matching(self):
        """Braces inside a string literal must not terminate the body early."""
        code = 'void f() { char *s = "a}b"; int x = 1; }'
        result = format_code(code)
        assert '"a}b"' in result
        assert "int x = 1" in result
        assert _brace_balanced(result)

    def test_escaped_quote_does_not_truncate_body(self):
        """An escaped quote inside a string must not desync brace matching."""
        code = 'int f() { char* s = "a\\"}b"; int x = 1; }'
        result = format_code(code)
        # The escaped-quote string is preserved verbatim.
        assert 'char* s = "a\\"}b";' in result
        # The body after the string must not be truncated.
        assert "int x = 1" in result
        assert _brace_balanced(result)

    def test_tokens_preceding_string_literal_preserved(self):
        """Tokens before a string literal on the same line must survive."""
        code = 'void f() { char *s = "hello"; int x = 1; }'
        result = format_code(code)
        # The full declaration including the variable name must be present.
        assert 'char *s = "hello";' in result
        assert "int x = 1" in result

    def test_char_literal_brace_preserved(self):
        """A brace inside a char literal must not affect brace matching."""
        code = "int f() { char c = '{'; int x = 1; }"
        result = format_code(code)
        assert "char c = '{';" in result
        assert "int x = 1" in result
        assert _brace_balanced(result)


class TestBinaryFunctionToDict:
    """Tests for binary_function_to_dict."""

    def _make_bf(self, function_name: str, entrypoint: str, raw_code: str) -> Any:
        class _BF:
            def __init__(self, name: str, ep: str, code: str) -> None:
                self.function_name = name
                self.entrypoint = ep
                self.raw_code = code

        return _BF(function_name, entrypoint, raw_code)

    def test_binary_function_to_dict_keys(self):
        """The dict must expose the exact keys the pipeline expects."""
        bf = self._make_bf("main", "0x401000", "int main() { return 0; }")
        result = binary_function_to_dict(bf)
        assert set(result.keys()) == {"functionName", "lowAddress", "tokenList", "raw_code"}
        assert result["functionName"] == "main"
        assert result["lowAddress"] == "0x401000"
        assert result["raw_code"] == "int main() { return 0; }"

    def test_binary_function_to_dict_token_list_split(self):
        """tokenList must be the whitespace-split raw_code."""
        bf = self._make_bf("main", "0x401000", "int  main() { return  0; }")
        result = binary_function_to_dict(bf)
        assert result["tokenList"] == ["int", "main()", "{", "return", "0;", "}"]


class TestBuildPredictionDetailsResponse:
    """Tests for build_prediction_details_response."""

    def test_build_prediction_details_response_shape(self):
        """The response must carry all six fields verbatim."""
        result = build_prediction_details_response(
            task_name="task-1",
            model_name="model-a",
            function_name="main",
            model_tokens="tok1 tok2",
            prediction_tokens="tok3 tok4",
        )
        assert result == {
            "task_name": "task-1",
            "model_name": "model-a",
            "function_name": "main",
            "model_tokens": "tok1 tok2",
            "prediction_tokens": "tok3 tok4",
            "confidence": None,
        }
        assert set(result.keys()) == {
            "task_name",
            "model_name",
            "function_name",
            "model_tokens",
            "prediction_tokens",
            "confidence",
        }

    def test_build_prediction_details_response_includes_confidence(self):
        """When a confidence value is provided it must be passed through."""
        result = build_prediction_details_response(
            task_name="task-1",
            model_name="model-a",
            function_name="main",
            model_tokens="tok1",
            prediction_tokens="tok2",
            confidence=87.5,
        )
        assert result["confidence"] == 87.5
