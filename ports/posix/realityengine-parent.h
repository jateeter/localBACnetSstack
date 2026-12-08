/**
 * @file
 * @brief Owned provider children stop when their supervisor disappears.
 * @copyright SPDX-License-Identifier: Apache-2.0
 */
#ifndef REALITYENGINE_PARENT_H
#define REALITYENGINE_PARENT_H
#if defined(RE_BACNET_SC_TLS13_ONLY)
#include <limits.h>
#include <pthread.h>
#include <stdlib.h>
#include <unistd.h>
static int realityengine_parent_alive(void)
{
    const char *value;
    char *end;
    unsigned long owner;
    value = getenv("RE_BACNET_PARENT_PID");
    if (!value) {
        return 1;
    }
    owner = strtoul(value, &end, 10);
    if (!*value || *end || !owner || owner > INT_MAX) {
        return 0;
    }
    return (unsigned long)getppid() == owner;
}
/* Initialization can block before the BACnet application loop starts. This
 * thread performs no BACnet calls and checks only the explicit owning parent. */
static void *realityengine_parent_monitor(void *unused)
{
    static const char message[] = "BACnet supervisor owner is no longer present\n";
    (void)unused;
    for (;;) {
        if (!realityengine_parent_alive()) {
            (void)write(STDERR_FILENO, message, sizeof(message) - 1);
            _exit(2);
        }
        usleep(100000);
    }
    return NULL;
}
static int realityengine_parent_watch(void)
{
    pthread_t monitor;
    if (!getenv("RE_BACNET_PARENT_PID")) {
        return 1;
    }
    if (pthread_create(&monitor, NULL, realityengine_parent_monitor, NULL)) {
        return 0;
    }
    if (pthread_detach(monitor)) {
        return 0;
    }
    return 1;
}
#endif
#endif
