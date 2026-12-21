/*
 * deep_beacon.c — representative source for the deep_beacon fixture.
 *
 * The behavioral scanner targets network C2 beaconing; the socket calls
 * below are represented for documentation and drift-checking only.
 */

void beacon(void)
{
    connect(sock, addr, len);
    send(sock, buf, n, 0);
}

void socket_open(void)
{
    beacon();
}

void net_stage(void)
{
    socket_open();
}

int main(void)
{
    net_stage();
    return 0;
}
