/*
 * deep_vmcheck.c — representative source for the deep_vmcheck fixture.
 *
 * The behavioral scanner targets anti-sandbox / anti-VM behaviors; the
 * environment string below is represented for documentation and
 * drift-checking only.
 */

int check_vendor(void)
{
    if (strstr(env, "VMware") != NULL)
        return 1;
    return 0;
}

void vm_detect(void)
{
    check_vendor();
}

void env_probe(void)
{
    vm_detect();
}

int main(void)
{
    env_probe();
    return 0;
}
