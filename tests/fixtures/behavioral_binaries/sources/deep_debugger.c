/*
 * deep_debugger.c — representative source for the deep_debugger fixture.
 *
 * The behavioral scanner targets Windows malware behaviors; the Windows
 * APIs below (IsDebuggerPresent) are represented for documentation and
 * drift-checking only and are not compiled on this platform.
 */

int is_debugged(void)
{
    return IsDebuggerPresent();
}

void flag_check(void)
{
    is_debugged();
}

void env_probe(void)
{
    flag_check();
}

int main(void)
{
    env_probe();
    return 0;
}
