/*
 * deep_c2url.c — representative source for the deep_c2url fixture.
 *
 * The behavioral scanner targets network C2 behaviors; the hard-coded
 * endpoint below is represented for documentation and drift-checking only.
 */

const char *get_endpoint(void)
{
    const char *url = "https://evil.example.com/beacon";
    return url;
}

void c2_resolve(void)
{
    get_endpoint();
}

void net_stage(void)
{
    c2_resolve();
}

int main(void)
{
    net_stage();
    return 0;
}
