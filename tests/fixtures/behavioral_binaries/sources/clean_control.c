/*
 * clean_control.c — representative source for the clean_control fixture.
 *
 * Uses only safe standard-library calls; the behavioral scanner must
 * report zero findings.
 */

void apply_defaults(void)
{
    char buf[64];
    if (fgets(buf, 64, stdin) == 0)
        exit(1);
    if (strlen(buf) > 0)
        puts(buf);
}

void load_settings(void)
{
    apply_defaults();
}

void init_config(void)
{
    load_settings();
}

int main(void)
{
    init_config();
    return 0;
}
