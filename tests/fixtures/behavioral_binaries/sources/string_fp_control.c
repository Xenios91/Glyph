/*
 * string_fp_control.c — representative source for the string_fp_control
 * fixture.
 *
 * The API name appears only as a string literal; it must NOT be reported
 * as an api_call finding (no call syntax, no pointer assignment).
 */

void display_banner(void)
{
    puts("IsDebuggerPresent");
}

void format_notice(void)
{
    display_banner();
}

void log_event(void)
{
    format_notice();
}

int main(void)
{
    log_event();
    return 0;
}
