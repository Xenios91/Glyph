/*
 * deep_timing.c — representative source for the deep_timing fixture.
 *
 * The behavioral scanner targets anti-sandbox timing heuristics; the
 * Windows API below (GetTickCount) is represented for documentation and
 * drift-checking only and is not compiled on this platform.
 */

int measure(void)
{
    DWORD t0 = GetTickCount();
    if (GetTickCount() - t0 > 100)
        return 1;
    return 0;
}

void time_check(void)
{
    measure();
}

void env_probe(void)
{
    time_check();
}

int main(void)
{
    env_probe();
    return 0;
}
