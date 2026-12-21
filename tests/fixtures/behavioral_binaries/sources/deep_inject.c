/*
 * deep_inject.c — representative source for the deep_inject fixture.
 *
 * The behavioral scanner targets Windows malware behaviors; the Windows
 * APIs below (WriteProcessMemory) are represented for documentation and
 * drift-checking only and are not compiled on this platform.
 */

void write_payload(void)
{
    WriteProcessMemory(hProc, addr, buf, len, NULL);
}

void alloc_remote(void)
{
    write_payload();
}

void inject_stage(void)
{
    alloc_remote();
}

int main(void)
{
    inject_stage();
    return 0;
}
