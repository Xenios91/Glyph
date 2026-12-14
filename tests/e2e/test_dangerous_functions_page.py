# pyright: reportUnknownMemberType=false, reportUnknownVariableType=false, reportUnknownArgumentType=false
"""Playwright tests for the dangerous functions scanner page.

Tests that the dangerous functions scanner page loads correctly and displays
the expected UI elements for scanning binaries for insecure functions.
"""

from typing import Any

from playwright.sync_api import expect

from tests.e2e.utils import BASE_URL, register_and_login


class TestDangerousFunctionsPage:
    """Tests for the dangerous functions scanner page."""

    def test_dangerous_functions_page_loads(self, page: Any, server: Any) -> None:
        """Test that the dangerous functions page loads with correct title."""
        register_and_login(page)

        page.goto(f"{BASE_URL}/getDangerousFunctions")
        page.wait_for_load_state("networkidle")

        expect(page).to_have_title("Glyph - Dangerous Function Scanner")

    def test_dangerous_functions_shows_scanner_controls(self, page: Any, server: Any) -> None:
        """Test that the scanner page shows the control elements."""
        register_and_login(page)

        page.goto(f"{BASE_URL}/getDangerousFunctions")
        page.wait_for_load_state("networkidle")

        # Check target type selector
        expect(page.locator("#scan-target-type")).to_be_visible()

        # Check target selector
        expect(page.locator("#scan-target-select")).to_be_visible()

        # Check scan button
        expect(page.locator("#scan-btn")).to_be_visible()

        # Check go back button
        expect(page.locator(".back-btn")).to_be_visible()

    def test_dangerous_functions_has_target_type_options(self, page: Any, server: Any) -> None:
        """Test that the scanner page has all three target type options."""
        register_and_login(page)

        page.goto(f"{BASE_URL}/getDangerousFunctions")
        page.wait_for_load_state("networkidle")

        # Check the target type dropdown has the expected options
        target_type = page.locator("#scan-target-type")
        options = target_type.locator("option")
        option_count = options.count()
        assert option_count == 3, f"Expected 3 target type options, got {option_count}"

    def test_dangerous_functions_shows_description(self, page: Any, server: Any) -> None:
        """Test that the scanner page shows a description text."""
        register_and_login(page)

        page.goto(f"{BASE_URL}/getDangerousFunctions")
        page.wait_for_load_state("networkidle")

        # Check description paragraph exists
        expect(page.locator(".scanner-description")).to_be_visible()


def _minimal_elf64() -> bytes:
    """Return a minimal 64-bit ELF header.

    libmagic classifies this as ``application/octet-stream`` (or an ELF type),
    both of which are accepted by the binary upload validator. The file does
    not need to be decompilable for the button-state test.
    """
    import struct

    e_ident = bytes([0x7F, 0x45, 0x4C, 0x46, 0x02, 0x01, 0x01, 0x00, 0x00, 0, 0, 0, 0, 0, 0])
    header = e_ident + struct.pack(
        "<HHIQQQIHHHHHH",
        2,  # e_type: ET_EXEC
        0x3E,  # e_machine: EM_X86_64
        1,  # e_version
        0x401000,  # e_entry
        64,  # e_phoff
        0,  # e_shoff
        0,  # e_flags
        64,  # e_ehsize
        56,  # e_phentsize
        1,  # e_phnum
        64,  # e_shentsize
        0,  # e_shnum
        0,  # e_shstrndx
    )
    return header


class TestLlmButtonState:
    """Tests for the 'Check with LLM' button enable/disable behavior."""

    def test_llm_button_disabled_with_no_target(self, page: Any, server: Any) -> None:
        """The LLM button is disabled until a scan target is selected."""
        register_and_login(page)

        page.goto(f"{BASE_URL}/getDangerousFunctions")
        page.wait_for_load_state("networkidle")

        # No target selected yet, so the LLM button must be disabled.
        expect(page.locator("#llm-check-btn")).to_be_disabled()

    def test_llm_button_enabled_when_binary_selected(self, page: Any, server: Any, tmp_path: Any) -> None:
        """The LLM button becomes enabled once a binary is selected as the target.

        Regression test: the button used to stay disabled even after a binary
        was selected because it only enabled after a scan produced findings.
        """
        register_and_login(page)

        # Upload a binary so at least one is available in the library.
        elf_path = tmp_path / "sample_elf"
        elf_path.write_bytes(_minimal_elf64())

        page.goto(f"{BASE_URL}/binary-library")
        page.wait_for_load_state("networkidle")

        page.locator("#binary-name").fill("llm_btn_regression_bin")
        page.locator("#upload-binary").set_input_files(str(elf_path))

        # Wait until the uploaded binary appears in the library table.
        page.wait_for_selector("#binaries-tbody tr", timeout=30000)

        # Go to the scanner page and switch the target type to binary.
        page.goto(f"{BASE_URL}/getDangerousFunctions")
        page.wait_for_load_state("networkidle")

        page.locator("#scan-target-type").select_option("binary")

        # Wait for the target dropdown to be populated and enabled.
        page.wait_for_function("() => !document.getElementById('scan-target-select').disabled")

        # Select the first available binary option (index 0 is the placeholder).
        page.locator("#scan-target-select").select_option(index=1)

        # The LLM button must now be enabled, even before any scan has run.
        expect(page.locator("#llm-check-btn")).to_be_enabled()


class TestScanButtonState:
    """Tests for the 'Scan' button enable/disable behavior."""

    def test_scan_button_disabled_after_scan_completed(self, page: Any, server: Any, tmp_path: Any) -> None:
        """The Scan button is disabled once a scan has already been performed
        for the selected target, and re-enabled when the stored results are
        deleted.

        Regression test: the button stayed enabled after a scan, so the same
        target could be scanned repeatedly even though its results (and the
        stored report) were already on screen.
        """
        register_and_login(page)

        # Upload a binary so at least one is available in the library.
        elf_path = tmp_path / "sample_elf"
        elf_path.write_bytes(_minimal_elf64())

        page.goto(f"{BASE_URL}/binary-library")
        page.wait_for_load_state("networkidle")

        page.locator("#binary-name").fill("scan_btn_regression_bin")
        page.locator("#upload-binary").set_input_files(str(elf_path))

        # Wait until the uploaded binary appears in the library table.
        page.wait_for_selector("#binaries-tbody tr", timeout=30000)

        # Go to the scanner page and switch the target type to binary.
        page.goto(f"{BASE_URL}/getDangerousFunctions")
        page.wait_for_load_state("networkidle")

        page.locator("#scan-target-type").select_option("binary")

        # Wait for the target dropdown to be populated and enabled.
        page.wait_for_function("() => !document.getElementById('scan-target-select').disabled")

        # Select the first available binary option (index 0 is the placeholder).
        page.locator("#scan-target-select").select_option(index=1)

        # A target is selected and no scan has run yet: the button is enabled.
        expect(page.locator("#scan-btn")).to_be_enabled()

        # Run a scan; the report is persisted and the results are displayed.
        page.locator("#scan-btn").click()
        page.wait_for_selector("#scan-summary", state="visible", timeout=30000)

        # A scan has already occurred for this target, so the button must
        # now be disabled.
        expect(page.locator("#scan-btn")).to_be_disabled()

        # Reload the page: the stored report is restored on target selection,
        # so the button must stay disabled.
        page.reload()
        page.wait_for_load_state("networkidle")

        page.locator("#scan-target-type").select_option("binary")
        page.wait_for_function("() => !document.getElementById('scan-target-select').disabled")
        page.locator("#scan-target-select").select_option(index=1)

        page.wait_for_selector("#stored-results-banner", state="visible", timeout=30000)
        expect(page.locator("#scan-btn")).to_be_disabled()

        # Deleting the stored report makes a new scan possible again, so the
        # button must be re-enabled.
        page.locator("#delete-stored-btn").click()
        page.wait_for_selector("#stored-results-banner", state="hidden", timeout=30000)
        expect(page.locator("#scan-btn")).to_be_enabled()

    def test_scan_button_state_reflects_scanned_target(self, page: Any, server: Any) -> None:
        """The Scan button is disabled while results for the selected target
        are on screen (fresh scan or restored stored report) and enabled
        otherwise."""
        register_and_login(page)

        page.goto(f"{BASE_URL}/getDangerousFunctions")
        page.wait_for_load_state("networkidle")

        # No target selected: the button must be disabled.
        expect(page.locator("#scan-btn")).to_be_disabled()

        # A target is selected but no scan has been performed yet: the
        # button must be enabled. (A matching option is appended first so the
        # select actually holds the value; assigning a value with no matching
        # option reverts the select to empty.)
        page.evaluate(
            """() => {
                targetTypeSelect.value = 'model';
                const opt = document.createElement('option');
                opt.value = 'uns-scanned-target';
                opt.textContent = 'uns-scanned-target';
                targetSelect.appendChild(opt);
                targetSelect.value = 'uns-scanned-target';
                lastScanData = null;
                updateScanButtonState();
            }"""
        )
        expect(page.locator("#scan-btn")).to_be_enabled()

        # A scan has already produced results for the selected target: the
        # button must be disabled.
        page.evaluate(
            """() => {
                lastScanData = {
                    model_name: 'uns-scanned-target',
                    results: [
                        {
                            function_name: 'strcpy',
                            containing_function: 'main',
                            entrypoint: '0x401000',
                        },
                    ],
                };
                updateScanButtonState();
            }"""
        )
        expect(page.locator("#scan-btn")).to_be_disabled()

        # Switching to a different target that has not been scanned yet
        # re-enables the button.
        page.evaluate(
            """() => {
                const opt = document.createElement('option');
                opt.value = 'uns-scanned-other';
                opt.textContent = 'uns-scanned-other';
                targetSelect.appendChild(opt);
                targetSelect.value = 'uns-scanned-other';
                updateScanButtonState();
            }"""
        )
        expect(page.locator("#scan-btn")).to_be_enabled()


class TestViewStoredButtonState:
    """Tests for the 'View Stored Results' button enable/disable behavior."""

    def test_view_stored_button_disabled_after_results_loaded(self, page: Any, server: Any, tmp_path: Any) -> None:
        """The 'View Stored Results' button is disabled once the stored
        results for the selected target are displayed on the page.

        Regression test: the button used to stay enabled after the stored
        results had been loaded, so it could be clicked repeatedly even
        though there was nothing left to load.
        """
        register_and_login(page)

        # Upload a binary so at least one is available in the library.
        elf_path = tmp_path / "sample_elf"
        elf_path.write_bytes(_minimal_elf64())

        page.goto(f"{BASE_URL}/binary-library")
        page.wait_for_load_state("networkidle")

        page.locator("#binary-name").fill("view_stored_btn_bin")
        page.locator("#upload-binary").set_input_files(str(elf_path))

        # Wait until the uploaded binary appears in the library table.
        page.wait_for_selector("#binaries-tbody tr", timeout=30000)

        # Go to the scanner page and switch the target type to binary.
        page.goto(f"{BASE_URL}/getDangerousFunctions")
        page.wait_for_load_state("networkidle")

        page.locator("#scan-target-type").select_option("binary")

        # Wait for the target dropdown to be populated and enabled.
        page.wait_for_function("() => !document.getElementById('scan-target-select').disabled")

        # Select the first available binary option (index 0 is the placeholder).
        page.locator("#scan-target-select").select_option(index=1)

        # No stored report yet: the banner (and its buttons) are hidden.
        expect(page.locator("#stored-results-banner")).to_be_hidden()

        # Run a scan; the report is persisted and the results are displayed.
        page.locator("#scan-btn").click()
        page.wait_for_selector("#scan-summary", state="visible", timeout=30000)

        # The banner now shows, but the stored results are already on
        # screen, so the "View Stored Results" button must be disabled.
        expect(page.locator("#stored-results-banner")).to_be_visible()
        expect(page.locator("#view-stored-btn")).to_be_disabled()

        # Reload the page: the stored results are restored automatically on
        # target selection, so the button must stay disabled.
        page.reload()
        page.wait_for_load_state("networkidle")

        page.locator("#scan-target-type").select_option("binary")
        page.wait_for_function("() => !document.getElementById('scan-target-select').disabled")
        page.locator("#scan-target-select").select_option(index=1)

        page.wait_for_selector("#stored-results-banner", state="visible", timeout=30000)
        expect(page.locator("#view-stored-btn")).to_be_disabled()


class TestClearLlmButtonState:
    """Tests for the 'Clear LLM Results' button enable/disable behavior."""

    def test_clear_llm_button_disabled_without_results(self, page: Any, server: Any) -> None:
        """The 'Clear LLM Results' button is disabled when the current target
        has no LLM analysis results to clear."""
        register_and_login(page)

        page.goto(f"{BASE_URL}/getDangerousFunctions")
        page.wait_for_load_state("networkidle")

        # No findings and no LLM results: the button must stay disabled.
        page.evaluate(
            """() => {
                lastScanData = null;
                llmResults = {};
                hasStoredLlmResults = false;
                updateClearLlmButtonState();
            }"""
        )

        expect(page.locator("#clear-stored-btn")).to_be_disabled()

    def test_clear_llm_button_enabled_when_findings_have_llm_results(self, page: Any, server: Any) -> None:
        """The 'Clear LLM Results' button becomes enabled dynamically once LLM
        results exist for the findings currently on screen.

        Regression test: the button only re-evaluated its state when the scan
        target was selected, so after a scan's findings were analyzed with the
        LLM the button stayed disabled even though results existed to clear.
        """
        register_and_login(page)

        page.goto(f"{BASE_URL}/getDangerousFunctions")
        page.wait_for_load_state("networkidle")

        # Simulate the state right after a scan produced findings for the
        # selected target and the LLM analysis of those findings completed:
        # fresh results are in memory while the stored-results flag still
        # reflects the pre-analysis check.
        page.evaluate(
            """() => {
                targetTypeSelect.value = 'model';
                // A matching option must exist or the select reverts to
                // empty, leaving no current target for the button state.
                const opt = document.createElement('option');
                opt.value = 'sim-target';
                opt.textContent = 'sim-target';
                targetSelect.appendChild(opt);
                targetSelect.value = 'sim-target';
                lastScanData = {
                    model_name: 'sim-target',
                    results: [
                        {
                            function_name: 'strcpy',
                            containing_function: 'main',
                            entrypoint: '0x401000',
                        },
                    ],
                };
                llmResults = {
                    0: {
                        status: 'success',
                        analysis: 'simulated analysis',
                        error: '',
                        model: 'simulated-model',
                        source: 'fresh',
                    },
                };
                hasStoredLlmResults = false;
                updateClearLlmButtonState();
            }"""
        )

        expect(page.locator("#clear-stored-btn")).to_be_enabled()


class TestLlmPendingSpinners:
    """Tests for the per-row LLM loading spinners shown while analysis runs."""

    def test_llm_spinner_shown_while_analysis_pending(self, page: Any, server: Any) -> None:
        """Each LLM cell shows a spinner while its finding's analysis
        is in flight, and the spinner is replaced once the result arrives."""
        register_and_login(page)

        page.goto(f"{BASE_URL}/getDangerousFunctions")
        page.wait_for_load_state("networkidle")

        # Build the results table as if a scan had just produced two findings
        page.evaluate(
            """() => {
                displayResults(
                    {
                        model_name: 'spinner-target',
                        critical_count: 1,
                        high_count: 1,
                        medium_count: 0,
                        low_count: 0,
                        total_found: 2,
                        total_functions_scanned: 100,
                        results: [
                            {
                                function_name: 'strcpy',
                                containing_function: 'main',
                                entrypoint: '0x401000',
                                severity: 'Critical',
                            },
                            {
                                function_name: 'gets',
                                containing_function: 'read_input',
                                entrypoint: '0x402000',
                                severity: 'High',
                            },
                        ],
                    },
                    'spinner-target'
                );
            }"""
        )
        page.wait_for_selector("#scan-results-body tr[data-index='0']")

        # Simulate the state right after "Check with LLM" was clicked: the
        # LLM request is in flight, so the first row's index is pending while
        # the second already has a result.
        page.evaluate(
            """() => {
                llmResults[1] = {
                    status: 'success',
                    analysis: 'simulated analysis',
                    error: '',
                    model: 'simulated-model',
                    source: 'fresh',
                };
                llmPendingIndices.add(0);
                renderLlmBadges();
            }"""
        )

        # The pending row shows the spinner, the finished row its result button.
        pending_cell = page.locator("#scan-results-body tr[data-index='0'] .llm-verdict-pending")
        expect(pending_cell).to_be_visible()
        expect(pending_cell.locator(".llm-spinner")).to_be_visible()
        expect(page.locator("#scan-results-body tr[data-index='1'] .llm-verdict-success")).to_be_visible()

        # When the pending result arrives, the spinner is replaced by the
        # result button.
        page.evaluate(
            """() => {
                llmResults[0] = {
                    status: 'success',
                    analysis: 'simulated analysis',
                    error: '',
                    model: 'simulated-model',
                    source: 'fresh',
                };
                llmPendingIndices.clear();
                renderLlmBadges();
            }"""
        )

        expect(page.locator("#scan-results-body .llm-verdict-pending")).to_have_count(0)
        expect(page.locator("#scan-results-body tr[data-index='0'] .llm-verdict-success")).to_be_visible()


class TestLlmMarkdownPreview:
    """Tests that the LLM analysis modal renders its content as a Markdown
    preview instead of raw text."""

    def _open_llm_modal_with_analysis(self, page: Any, analysis: str) -> None:
        """Build scan results plus one successful LLM result and open the
        LLM modal for that finding."""
        page.evaluate(
            """(analysis) => {
                targetTypeSelect.value = 'model';
                targetSelect.value = 'md-target';
                lastScanData = {
                    model_name: 'md-target',
                    results: [
                        {
                            function_name: 'strcpy',
                            containing_function: 'main',
                            entrypoint: '0x401000',
                        },
                    ],
                };
                llmResults = {
                    0: {
                        status: 'success',
                        analysis: analysis,
                        error: '',
                        model: 'simulated-model',
                        source: 'fresh',
                    },
                };
                openLlmModal(0);
            }""",
            analysis,
        )

    def test_llm_modal_renders_markdown_preview(self, page: Any, server: Any) -> None:
        """The LLM analysis is rendered as formatted Markdown (headings,
        lists, code) rather than shown as raw text."""
        register_and_login(page)

        page.goto(f"{BASE_URL}/getDangerousFunctions")
        page.wait_for_load_state("networkidle")

        # The Markdown renderer script must be loaded on the page.
        expect(page.locator("script[src*='js/markdown.js']")).to_have_count(1)
        assert page.evaluate("() => typeof renderMarkdown === 'function'") is True

        self._open_llm_modal_with_analysis(
            page,
            "# Exploitability\n\nThis is **plausible** because `strcpy` copies without bounds.\n\n"
            "## Risk\n\n- High confidence\n- Disagree with catalog severity\n\n"
            "```\nstrcpy(buf, input);\n```\n",
        )

        analysis = page.locator("#llm-modal-analysis")
        expect(analysis).to_be_visible()

        # Markdown structure is rendered as real elements, not raw text.
        expect(analysis.locator("h1")).to_have_text("Exploitability")
        expect(analysis.locator("h2")).to_have_text("Risk")
        expect(analysis.locator("strong")).to_have_text("plausible")
        expect(analysis.locator("code").first).to_have_text("strcpy")
        expect(analysis.locator("li")).to_have_count(2)
        expect(analysis.locator("pre code")).to_contain_text("strcpy(buf, input);")

        # The raw Markdown source markers must not be visible as literal text.
        expect(analysis).not_to_contain_text("**plausible**")
        expect(analysis).not_to_contain_text("```")

    def test_llm_modal_escapes_raw_html_in_analysis(self, page: Any, server: Any) -> None:
        """Raw HTML in the LLM analysis is escaped and shown as literal
        text; it is never injected into the DOM."""
        register_and_login(page)

        page.goto(f"{BASE_URL}/getDangerousFunctions")
        page.wait_for_load_state("networkidle")

        self._open_llm_modal_with_analysis(
            page,
            "Analysis with <script>window.__pwned = true;</script> and <b>bold</b> tags.",
        )

        analysis = page.locator("#llm-modal-analysis")
        expect(analysis).to_be_visible()

        # No script or bold element may be created from the raw HTML.
        expect(analysis.locator("script")).to_have_count(0)
        expect(analysis.locator("b")).to_have_count(0)
        # The raw tags are displayed as escaped literal text.
        expect(analysis).to_contain_text("<script>")
        expect(analysis).to_contain_text("<b>bold</b>")
        # The payload never executed.
        assert page.evaluate("() => window.__pwned") is None

    def test_llm_modal_renders_markdown_links_safely(self, page: Any, server: Any) -> None:
        """Markdown links are rendered as anchors, but unsafe URL schemes
        (e.g. javascript:) are dropped and kept as plain text."""
        register_and_login(page)

        page.goto(f"{BASE_URL}/getDangerousFunctions")
        page.wait_for_load_state("networkidle")

        self._open_llm_modal_with_analysis(
            page,
            "See [CWE-120](https://cwe.mitre.org/data/definitions/120.html) "
            "and [unsafe](javascript:alert(1)) for details.",
        )

        analysis = page.locator("#llm-modal-analysis")
        expect(analysis).to_be_visible()

        # The safe link is rendered as an anchor with its target URL.
        safe_link = analysis.locator("a", has_text="CWE-120")
        expect(safe_link).to_have_attribute("href", "https://cwe.mitre.org/data/definitions/120.html")
        # The unsafe link is not rendered as an anchor.
        expect(analysis.locator("a", has_text="unsafe")).to_have_count(0)
        expect(analysis).to_contain_text("unsafe")

    def test_llm_modal_invalid_markdown_degrades_gracefully(self, page: Any, server: Any) -> None:
        """Malformed Markdown (unclosed fences, unbalanced emphasis, broken
        links, stray table pipes) must not break the modal: the content is
        still displayed, degraded to plain text where needed, and no page
        error is raised."""
        register_and_login(page)

        page.goto(f"{BASE_URL}/getDangerousFunctions")
        page.wait_for_load_state("networkidle")

        # Collect page errors to prove the renderer did not throw.
        page_errors: list = []
        page.on("pageerror", lambda error: page_errors.append(str(error)))

        self._open_llm_modal_with_analysis(
            page,
            "Unclosed fence:\n```\nint x = 1;\n\n"
            "**unclosed bold and *unclosed italic\n"
            "[broken link with no url\n"
            "| header | without separator row\n"
            "~~~unclosed tilde fence\n"
            "#unclosed heading marker text\n",
        )

        analysis = page.locator("#llm-modal-analysis")
        expect(analysis).to_be_visible()

        # The modal content is non-empty: the source text is displayed even
        # though it is not valid Markdown.
        expect(analysis).to_contain_text("int x = 1;")
        expect(analysis).to_contain_text("unclosed bold")
        expect(analysis).to_contain_text("broken link with no url")
        expect(analysis).to_contain_text("header")

        # The renderer must not have thrown any page-level error.
        assert page_errors == []


def _display_sort_fixture(page: Any) -> None:
    """Render a deterministic set of scan results for sorting tests.

    The findings are deliberately out of alphabetical order and mixed by
    severity so each sortable column produces an observable re-ordering.
    """
    page.evaluate(
        """() => {
            targetTypeSelect.value = 'model';
            targetSelect.value = 'sort-target';
            displayResults(
                {
                    model_name: 'sort-target',
                    critical_count: 1,
                    high_count: 1,
                    medium_count: 1,
                    low_count: 1,
                    total_found: 4,
                    total_functions_scanned: 100,
                    results: [
                        {
                            function_name: 'system',
                            containing_function: 'run_command',
                            entrypoint: '0x403000',
                            severity: 'Critical',
                        },
                        {
                            function_name: 'strcpy',
                            containing_function: 'main',
                            entrypoint: '0x401000',
                            severity: 'Low',
                        },
                        {
                            function_name: 'gets',
                            containing_function: 'read_input',
                            entrypoint: '0x402000',
                            severity: 'High',
                        },
                        {
                            function_name: 'sprintf',
                            containing_function: 'format_msg',
                            entrypoint: '0x404000',
                            severity: 'Medium',
                        },
                    ],
                },
                'sort-target'
            );
        }"""
    )
    page.wait_for_selector("#scan-results-body tr[data-index='0']")


def _visible_row_function_names(page: Any) -> list:
    """Return the dangerous-function names of the currently visible rows."""
    return page.evaluate(
        """() => Array.from(
            document.querySelectorAll('#scan-results-body tr')
        )
            .filter((row) => row.style.display !== 'none')
            .map((row) => row.cells[0].textContent.trim())"""
    )


class TestColumnSorting:
    """Tests for sorting the scan results table by column header."""

    def test_sort_headers_are_present_and_unsorted_initially(self, page: Any, server: Any) -> None:
        """Every results column header is sortable and starts unsorted."""
        register_and_login(page)

        page.goto(f"{BASE_URL}/getDangerousFunctions")
        page.wait_for_load_state("networkidle")

        _display_sort_fixture(page)

        expected_keys = ["function_name", "containing_function", "severity", "taint", "llm"]
        for key in expected_keys:
            header = page.locator(f'.scan-results-table th[data-sort="{key}"]')
            expect(header).to_have_count(1)
            expect(header).to_have_attribute("aria-sort", "none")

    def test_sort_by_function_name_toggles_direction(self, page: Any, server: Any) -> None:
        """Clicking the 'Dangerous Function' header sorts ascending, and a
        second click reverses the order."""
        register_and_login(page)

        page.goto(f"{BASE_URL}/getDangerousFunctions")
        page.wait_for_load_state("networkidle")

        _display_sort_fixture(page)

        header = page.locator('.scan-results-table th[data-sort="function_name"]')

        # First click: ascending alphabetical order.
        header.click()
        expect(header).to_have_attribute("aria-sort", "ascending")
        assert _visible_row_function_names(page) == ["gets", "sprintf", "strcpy", "system"]

        # Second click on the same header: descending order.
        header.click()
        expect(header).to_have_attribute("aria-sort", "descending")
        assert _visible_row_function_names(page) == ["system", "strcpy", "sprintf", "gets"]

    def test_sort_by_severity_uses_severity_rank(self, page: Any, server: Any) -> None:
        """Sorting by severity orders findings by severity rank (Critical
        first), not by the alphabetical label."""
        register_and_login(page)

        page.goto(f"{BASE_URL}/getDangerousFunctions")
        page.wait_for_load_state("networkidle")

        _display_sort_fixture(page)

        header = page.locator('.scan-results-table th[data-sort="severity"]')
        header.click()

        # Ascending severity rank: Critical, High, Medium, Low.
        assert _visible_row_function_names(page) == ["system", "gets", "sprintf", "strcpy"]

        # Descending: Low, Medium, High, Critical.
        header.click()
        assert _visible_row_function_names(page) == ["strcpy", "sprintf", "gets", "system"]

    def test_sort_by_containing_function(self, page: Any, server: Any) -> None:
        """Sorting by the 'Containing Function' header orders rows by the
        containing function name."""
        register_and_login(page)

        page.goto(f"{BASE_URL}/getDangerousFunctions")
        page.wait_for_load_state("networkidle")

        _display_sort_fixture(page)

        header = page.locator('.scan-results-table th[data-sort="containing_function"]')
        header.click()

        assert _visible_row_function_names(page) == [
            "sprintf",  # format_msg
            "strcpy",  # main
            "gets",  # read_input
            "system",  # run_command
        ]

    def test_sorting_keeps_llm_buttons_attached_to_findings(self, page: Any, server: Any) -> None:
        """LLM verdict buttons are keyed by the original finding index, so
        sorting must not move a button to a different row."""
        register_and_login(page)

        page.goto(f"{BASE_URL}/getDangerousFunctions")
        page.wait_for_load_state("networkidle")

        _display_sort_fixture(page)

        # Give the first finding (original index 0, 'system') an LLM result.
        page.evaluate(
            """() => {
                llmResults[0] = {
                    status: 'success',
                    analysis: 'simulated analysis',
                    error: '',
                    model: 'simulated-model',
                    source: 'fresh',
                };
                renderLlmBadges();
            }"""
        )
        expect(page.locator("#scan-results-body tr[data-index='0'] .llm-verdict-success")).to_be_visible()

        # Sort by containing function: 'system' (run_command) moves to the
        # second visible row, but its button must travel with it.
        page.locator('.scan-results-table th[data-sort="containing_function"]').click()

        expect(page.locator("#scan-results-body tr[data-index='0'] .llm-verdict-success")).to_be_visible()
        expect(page.locator("#scan-results-body .llm-verdict-success")).to_have_count(1)
        # The button sits in the row that still shows 'system'.
        button_row = page.locator("#scan-results-body tr:has(.llm-verdict-success)")
        expect(button_row.locator("td").first).to_have_text("system")

    def test_sorting_resets_when_new_results_displayed(self, page: Any, server: Any) -> None:
        """Displaying a new scan result resets the table to its original
        order and clears the sort indicators."""
        register_and_login(page)

        page.goto(f"{BASE_URL}/getDangerousFunctions")
        page.wait_for_load_state("networkidle")

        _display_sort_fixture(page)

        # Sort ascending by function name, then display a different report.
        page.locator('.scan-results-table th[data-sort="function_name"]').click()
        expect(page.locator('.scan-results-table th[data-sort="function_name"]')).to_have_attribute(
            "aria-sort", "ascending"
        )

        page.evaluate(
            """() => {
                displayResults(
                    {
                        model_name: 'sort-target-2',
                        critical_count: 1,
                        high_count: 0,
                        medium_count: 0,
                        low_count: 0,
                        total_found: 2,
                        total_functions_scanned: 50,
                        results: [
                            {
                                function_name: 'gets',
                                containing_function: 'a',
                                entrypoint: '0x1000',
                                severity: 'Critical',
                            },
                            {
                                function_name: 'strcpy',
                                containing_function: 'b',
                                entrypoint: '0x2000',
                                severity: 'High',
                            },
                        ],
                    },
                    'sort-target-2'
                );
            }"""
        )

        # The new report shows in its original (unsorted) order and no header
        # carries a sort indicator.
        assert _visible_row_function_names(page) == ["gets", "strcpy"]
        for key in ["function_name", "containing_function", "severity", "taint", "llm"]:
            expect(page.locator(f'.scan-results-table th[data-sort="{key}"]')).to_have_attribute("aria-sort", "none")

    def test_sorting_works_with_pagination(self, page: Any, server: Any) -> None:
        """Sorting re-orders the full result set while pagination continues
        to page through the sorted rows."""
        register_and_login(page)

        page.goto(f"{BASE_URL}/getDangerousFunctions")
        page.wait_for_load_state("networkidle")

        # Twelve findings named f10..f12 and f1..f9 in non-sorted order so
        # the default page size (10) splits the sorted list across two pages.
        page.evaluate(
            """() => {
                targetTypeSelect.value = 'model';
                targetSelect.value = 'sort-pag-target';
                const names = ['f10', 'f2', 'f11', 'f1', 'f12', 'f3', 'f4', 'f5', 'f6', 'f7', 'f8', 'f9'];
                displayResults(
                    {
                        model_name: 'sort-pag-target',
                        critical_count: 0,
                        high_count: 0,
                        medium_count: 0,
                        low_count: names.length,
                        total_found: names.length,
                        total_functions_scanned: 200,
                        results: names.map((name, i) => ({
                            function_name: name,
                            containing_function: 'containing_' + name,
                            entrypoint: '0x' + (0x1000 + i),
                            severity: 'Low',
                        })),
                    },
                    'sort-pag-target'
                );
            }"""
        )
        page.wait_for_selector("#scan-results-body tr[data-index='0']")

        # Sort ascending by function name (string sort: f1, f10, f11, ...).
        page.locator('.scan-results-table th[data-sort="function_name"]').click()

        # Page 1 shows the first ten sorted names.
        assert _visible_row_function_names(page) == [
            "f1",
            "f10",
            "f11",
            "f12",
            "f2",
            "f3",
            "f4",
            "f5",
            "f6",
            "f7",
        ]
        expect(page.locator("#scan-results-pagination .pagination-info")).to_contain_text(
            "Showing 1–10 of 12"  # noqa: RUF001 - UI renders an en-dash range (see static/js/common.js)
        )

        # Page 2 shows the remaining sorted names.
        page.locator("#scan-results-pagination #_scan_results_pagination_next-page").click()
        assert _visible_row_function_names(page) == ["f8", "f9"]


def _display_taint_fixture(page: Any, target_type: str, target_value: str) -> None:
    """Render a couple of findings with a specific scan target type/value.

    Drives ``displayResults`` directly so the taint-button enable logic can be
    exercised without a real binary upload (a minimal ELF yields no
    decompilable functions, hence no findings to open).
    """
    page.evaluate(
        """(args) => {
            targetTypeSelect.value = args.targetType;
            // targetSelect starts with only an empty placeholder option, so set
            // .value to a non-existent value is a no-op; append a matching option.
            const opt = document.createElement('option');
            opt.value = args.targetValue;
            opt.textContent = args.targetValue;
            targetSelect.appendChild(opt);
            targetSelect.value = args.targetValue;
            // Mirror the real scan flow: the report's model_name is the target's
            // display name (e.g. "Binary 5" for binaries), which is what
            // hasFindingsForCurrentTarget() compares against.
            const modelName =
                typeof getCurrentTargetName === 'function' ? getCurrentTargetName() : args.targetValue;
            displayResults(
                {
                    model_name: modelName,
                    critical_count: 1,
                    high_count: 1,
                    medium_count: 0,
                    low_count: 0,
                    total_found: 2,
                    total_functions_scanned: 50,
                    results: [
                        {
                            function_name: 'strcpy',
                            containing_function: 'main',
                            entrypoint: '0x401000',
                            severity: 'High',
                        },
                        {
                            function_name: 'system',
                            containing_function: 'run_cmd',
                            entrypoint: '0x402000',
                            severity: 'Critical',
                        },
                    ],
                },
                modelName
            );
        }""",
        {"targetType": target_type, "targetValue": target_value},
    )
    page.wait_for_selector("#scan-results-body tr[data-index='0']")


def _open_first_finding_row(page: Any) -> None:
    """Click the first result row to open the per-finding context modal."""
    page.locator("#scan-results-body tr[data-index='0']").click()
    page.wait_for_selector("#context-modal", state="visible")


class TestTaintButtonState:
    """Tests for the 'Run Taint Analysis' button enable/disable behavior."""

    def test_taint_button_present_in_context_modal(self, page: Any, server: Any) -> None:
        """The context modal contains the per-finding taint analysis button."""
        register_and_login(page)

        page.goto(f"{BASE_URL}/getDangerousFunctions")
        page.wait_for_load_state("networkidle")

        expect(page.locator("#taint-analyze-btn")).to_have_count(1)
        expect(page.locator("#taint-analyze-btn")).to_have_attribute("aria-label", "Run taint analysis")

    def test_taint_button_disabled_for_model_target(self, page: Any, server: Any) -> None:
        """The taint button stays disabled for model targets, even with a row open,
        because taint analysis requires a binaryId (only binary targets have one)."""
        register_and_login(page)

        page.goto(f"{BASE_URL}/getDangerousFunctions")
        page.wait_for_load_state("networkidle")

        _display_taint_fixture(page, "model", "taint-model-target")
        _open_first_finding_row(page)

        btn = page.locator("#taint-analyze-btn")
        expect(btn).to_be_disabled()
        expect(btn).to_have_attribute("title", "Taint analysis requires a binary target")

    def test_taint_button_disabled_for_task_target(self, page: Any, server: Any) -> None:
        """The taint button stays disabled for task targets, even with a row open."""
        register_and_login(page)

        page.goto(f"{BASE_URL}/getDangerousFunctions")
        page.wait_for_load_state("networkidle")

        _display_taint_fixture(page, "task", "taint-task-target")
        _open_first_finding_row(page)

        btn = page.locator("#taint-analyze-btn")
        expect(btn).to_be_disabled()
        expect(btn).to_have_attribute("title", "Taint analysis requires a binary target")

    def test_taint_button_enabled_for_binary_target(self, page: Any, server: Any) -> None:
        """The taint button becomes enabled once a binary target is selected and a
        finding row is open in the context modal."""
        register_and_login(page)

        page.goto(f"{BASE_URL}/getDangerousFunctions")
        page.wait_for_load_state("networkidle")

        _display_taint_fixture(page, "binary", "taint-binary-target")

        # No row open yet: the per-finding button must remain disabled.
        expect(page.locator("#taint-analyze-btn")).to_be_disabled()

        # Open a finding row: the button must now be enabled.
        _open_first_finding_row(page)

        btn = page.locator("#taint-analyze-btn")
        expect(btn).to_be_enabled()


class TestTaintBatchButtonState:
    """Tests for the 'Run Taint Analysis' batch button enable/disable
    behavior and its loading state."""

    def test_taint_all_button_disabled_initially(self, page: Any, server: Any) -> None:
        """The batch button is disabled before any scan has produced findings."""
        register_and_login(page)

        page.goto(f"{BASE_URL}/getDangerousFunctions")
        page.wait_for_load_state("networkidle")

        btn = page.locator("#taint-all-btn")
        expect(btn).to_have_count(1)
        expect(btn).to_have_attribute("aria-label", "Run taint analysis for all findings")
        expect(btn).to_be_disabled()

    def test_taint_all_button_enabled_for_binary_target_with_findings(self, page: Any, server: Any) -> None:
        """The batch button becomes enabled once a binary target has findings."""
        register_and_login(page)

        page.goto(f"{BASE_URL}/getDangerousFunctions")
        page.wait_for_load_state("networkidle")

        _display_taint_fixture(page, "binary", "taint-batch-target")

        expect(page.locator("#taint-all-btn")).to_be_enabled()

    def test_taint_all_button_disabled_for_model_target(self, page: Any, server: Any) -> None:
        """The batch button stays disabled for model targets (no binaryId)."""
        register_and_login(page)

        page.goto(f"{BASE_URL}/getDangerousFunctions")
        page.wait_for_load_state("networkidle")

        _display_taint_fixture(page, "model", "taint-batch-model")

        btn = page.locator("#taint-all-btn")
        expect(btn).to_be_disabled()
        expect(btn).to_have_attribute("title", "Taint analysis requires a binary target")

    def test_taint_all_button_disabled_for_task_target(self, page: Any, server: Any) -> None:
        """The batch button stays disabled for task targets (no binaryId)."""
        register_and_login(page)

        page.goto(f"{BASE_URL}/getDangerousFunctions")
        page.wait_for_load_state("networkidle")

        _display_taint_fixture(page, "task", "taint-batch-task")

        btn = page.locator("#taint-all-btn")
        expect(btn).to_be_disabled()
        expect(btn).to_have_attribute("title", "Taint analysis requires a binary target")

    def test_taint_all_button_loading_state_toggles(self, page: Any, server: Any) -> None:
        """The batch button swaps to a loading label while the request is in
        flight and re-enables when it completes."""
        register_and_login(page)

        page.goto(f"{BASE_URL}/getDangerousFunctions")
        page.wait_for_load_state("networkidle")

        _display_taint_fixture(page, "binary", "taint-batch-loading")
        expect(page.locator("#taint-all-btn")).to_be_enabled()

        # Simulate the in-flight state right after the button was clicked.
        page.evaluate("setTaintAllLoading(true)")
        btn = page.locator("#taint-all-btn")
        expect(btn).to_be_disabled()
        assert (
            page.evaluate("() => document.querySelector('#taint-all-btn .btn-text').classList.contains('is-hidden')")
            is True
        )
        assert (
            page.evaluate("() => document.querySelector('#taint-all-btn .btn-loading').classList.contains('is-hidden')")
            is False
        )

        # When the request completes the button re-enables for the binary target.
        page.evaluate("setTaintAllLoading(false)")
        expect(btn).to_be_enabled()
        assert (
            page.evaluate("() => document.querySelector('#taint-all-btn .btn-text').classList.contains('is-hidden')")
            is False
        )
        assert (
            page.evaluate("() => document.querySelector('#taint-all-btn .btn-loading').classList.contains('is-hidden')")
            is True
        )

    def test_taint_all_button_disabled_while_analysis_pending(self, page: Any, server: Any) -> None:
        """The batch button is disabled while any finding's taint analysis is
        still pending, and re-enables once all complete."""
        register_and_login(page)

        page.goto(f"{BASE_URL}/getDangerousFunctions")
        page.wait_for_load_state("networkidle")

        _display_taint_fixture(page, "binary", "taint-batch-pending")
        expect(page.locator("#taint-all-btn")).to_be_enabled()

        # Mark one finding as still being analyzed.
        page.evaluate(
            """() => {
                taintPendingIndices.add(0);
                updateTaintAllButtonState();
            }"""
        )
        expect(page.locator("#taint-all-btn")).to_be_disabled()

        # Once the pending analysis resolves, the button re-enables.
        page.evaluate(
            """() => {
                taintPendingIndices.clear();
                updateTaintAllButtonState();
            }"""
        )
        expect(page.locator("#taint-all-btn")).to_be_enabled()


class TestTaintColumn:
    """Tests for the Taint column: header, per-row status badge, and sorting."""

    def test_taint_column_header_present_and_sortable(self, page: Any, server: Any) -> None:
        """The Taint column header is present, sortable, and starts unsorted."""
        register_and_login(page)

        page.goto(f"{BASE_URL}/getDangerousFunctions")
        page.wait_for_load_state("networkidle")

        _display_taint_fixture(page, "binary", "taint-col-target")

        header = page.locator('.scan-results-table th[data-sort="taint"]')
        expect(header).to_have_count(1)
        expect(header).to_have_attribute("aria-sort", "none")
        expect(header).to_have_text("Taint")

    def test_taint_cell_placeholder_before_analysis(self, page: Any, server: Any) -> None:
        """Each Taint cell shows a placeholder dash until analysis runs."""
        register_and_login(page)

        page.goto(f"{BASE_URL}/getDangerousFunctions")
        page.wait_for_load_state("networkidle")

        _display_taint_fixture(page, "binary", "taint-col-placeholder")

        for index in ("0", "1"):
            cell = page.locator(f"#scan-results-body tr[data-index='{index}'] .taint-cell")
            expect(cell.locator(".taint-status-placeholder")).to_have_count(1)

    def test_taint_status_badge_when_user_impacted(self, page: Any, server: Any) -> None:
        """A finding whose sink is reachable from user input shows a
        'User-reachable' status badge and no checkbox."""
        register_and_login(page)

        page.goto(f"{BASE_URL}/getDangerousFunctions")
        page.wait_for_load_state("networkidle")

        _display_taint_fixture(page, "binary", "taint-col-impacted")

        page.evaluate(
            """() => {
                taintResults[0] = {
                    status: 'success',
                    report: { user_impacted: true },
                    user_impacted: true,
                    source: 'fresh',
                };
                renderTaintBadges();
            }"""
        )

        row0 = page.locator("#scan-results-body tr[data-index='0'] .taint-cell")
        expect(row0.locator("input[type='checkbox']")).to_have_count(0)
        expect(row0.locator(".taint-status-impacted")).to_have_text("User-reachable")

    def test_taint_status_badge_when_not_impacted(self, page: Any, server: Any) -> None:
        """A finding whose sink is not reachable shows a 'Not reachable'
        status badge and no checkbox."""
        register_and_login(page)

        page.goto(f"{BASE_URL}/getDangerousFunctions")
        page.wait_for_load_state("networkidle")

        _display_taint_fixture(page, "binary", "taint-col-safe")

        page.evaluate(
            """() => {
                taintResults[1] = {
                    status: 'success',
                    report: { user_impacted: false },
                    user_impacted: false,
                    source: 'fresh',
                };
                renderTaintBadges();
            }"""
        )

        row1 = page.locator("#scan-results-body tr[data-index='1'] .taint-cell")
        expect(row1.locator("input[type='checkbox']")).to_have_count(0)
        expect(row1.locator(".taint-status-safe")).to_have_text("Not reachable")

    def test_taint_cell_error_state(self, page: Any, server: Any) -> None:
        """A finding whose analysis failed shows an 'Error' button in the cell."""
        register_and_login(page)

        page.goto(f"{BASE_URL}/getDangerousFunctions")
        page.wait_for_load_state("networkidle")

        _display_taint_fixture(page, "binary", "taint-col-error")

        page.evaluate(
            """() => {
                taintResults[0] = {
                    status: 'error',
                    report: {},
                    error: "Sink function 'strcpy' not found in binary 1",
                    source: 'fresh',
                };
                renderTaintBadges();
            }"""
        )

        cell = page.locator("#scan-results-body tr[data-index='0'] .taint-cell")
        expect(cell.locator(".taint-status-error")).to_have_text("Error")

    def test_taint_cell_pending_spinner(self, page: Any, server: Any) -> None:
        """A finding whose analysis is in flight shows a spinner in the cell."""
        register_and_login(page)

        page.goto(f"{BASE_URL}/getDangerousFunctions")
        page.wait_for_load_state("networkidle")

        _display_taint_fixture(page, "binary", "taint-col-pending")

        page.evaluate(
            """() => {
                taintPendingIndices.add(0);
                renderTaintBadges();
            }"""
        )

        cell = page.locator("#scan-results-body tr[data-index='0'] .taint-cell")
        expect(cell.locator(".taint-status-pending")).to_be_visible()
        expect(cell.locator(".taint-spinner")).to_be_visible()

    def test_sort_by_taint_column_orders_impacted_first(self, page: Any, server: Any) -> None:
        """Sorting by the Taint column puts user-reachable findings first."""
        register_and_login(page)

        page.goto(f"{BASE_URL}/getDangerousFunctions")
        page.wait_for_load_state("networkidle")

        _display_taint_fixture(page, "binary", "taint-col-sort")

        # strcpy (index 0) is user-reachable; system (index 1) is not.
        page.evaluate(
            """() => {
                taintResults[0] = { status: 'success', report: {}, user_impacted: true, source: 'fresh' };
                taintResults[1] = { status: 'success', report: {}, user_impacted: false, source: 'fresh' };
                renderTaintBadges();
            }"""
        )

        header = page.locator('.scan-results-table th[data-sort="taint"]')
        header.click()
        expect(header).to_have_attribute("aria-sort", "ascending")
        assert _visible_row_function_names(page) == ["strcpy", "system"]

        header.click()
        expect(header).to_have_attribute("aria-sort", "descending")
        assert _visible_row_function_names(page) == ["system", "strcpy"]
