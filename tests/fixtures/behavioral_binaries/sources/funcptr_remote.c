/*
 * funcptr_remote.c — representative source for the funcptr_remote fixture.
 *
 * The behavioral scanner targets process-injection behaviors; the Windows
 * API below (CreateRemoteThread) is obtained through a function pointer
 * (no direct call syntax) and is represented for documentation and
 * drift-checking only and is not compiled on this platform.
 */

void spawn_thread(void)
{
    void (*start)(LPVOID) = CreateRemoteThread;
    start(hThread, attr, 0, 0, NULL, NULL, NULL);
}

void bind_remote(void)
{
    spawn_thread();
}

void inject_stage(void)
{
    bind_remote();
}

int main(void)
{
    inject_stage();
    return 0;
}
