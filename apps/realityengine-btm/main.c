/**
 * @file
 * @brief Read-only BACnet/SC observation surface for the governed BTM
 * simulator.
 * @copyright SPDX-License-Identifier: Apache-2.0
 * @note Initialization follows apps/server-basic/main.c, Steve Karg 2024.
 */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <math.h>
#include <sys/stat.h>
#include <time.h>
#include "bacnet/bacdef.h"
#include "bacnet/apdu.h"
#include "bacnet/basic/sys/mstimer.h"
#include "bacnet/basic/server/bacnet_basic.h"
#include "bacnet/basic/server/bacnet_port.h"
#include "bacnet/basic/object/device.h"
#include "bacnet/basic/object/ai.h"
#include "bacnet/basic/service/h_noserv.h"
#include "bacnet/basic/service/h_apdu.h"
#include "bacnet/datalink/datalink.h"
#include "../../ports/posix/realityengine-parent.h"
#include "bacnet/datalink/dlenv.h"

#if !BACDL_BSC || !defined(RE_BACNET_SC_TLS13_ONLY)
#error "The RealityEngine BTM provider requires BACnet/SC; no IP fallback"
#endif
#define MAX_POINTS 256
struct point {
    unsigned instance;
    unsigned units;
    float value;
    unsigned quality;
    char name[128];
};
static struct point Points[MAX_POINTS];
static unsigned Count;
static const char *Snapshot;
static struct mstimer Poll_Timer;

static unsigned load(struct point *rows)
{
    FILE *f;
    unsigned n = 0, j;
    int parsed;
    struct stat info;
    char line[512], trailing;
    if (stat(Snapshot, &info) != 0 || info.st_size > 131072 ||
        time(NULL) - info.st_mtime > 2 || info.st_mtime > time(NULL) + 1) {
        return 0;
    }
    f = fopen(Snapshot, "r");
    if (!f) {
        return 0;
    }
    while (fgets(line, sizeof(line), f)) {
        if (n >= MAX_POINTS) {
            n = 0;
            break;
        }
        parsed = sscanf(
            line, "%u,%u,%f,%u,%127[^\r\n]%c", &rows[n].instance,
            &rows[n].units, &rows[n].value, &rows[n].quality, rows[n].name,
            &trailing);
        if (parsed < 5 || rows[n].instance > BACNET_MAX_INSTANCE ||
            rows[n].units > 65535 || !isfinite(rows[n].value)) {
            n = 0;
            break;
        }
        for (j = 0; j < n; j++) {
            if (rows[j].instance == rows[n].instance) {
                fclose(f);
                return 0;
            }
        }
        n++;
    }
    if (ferror(f)) {
        n = 0;
    }
    fclose(f);
    return n;
}

static void initialize(void *context)
{
    unsigned i;
    (void)context;
    Count = load(Points);
    if (!Count) {
        fprintf(stderr, "Bounded fresh BTM snapshot required\n");
        exit(2);
    }
    for (i = 0; i < Count; i++) {
        Analog_Input_Create(Points[i].instance);
        Analog_Input_Name_Set(Points[i].instance, Points[i].name);
        Analog_Input_Description_Set(
            Points[i].instance,
            "SYNTHETIC reduced-order BTM observation; FSGIM mapping review "
            "pending");
        Analog_Input_Units_Set(
            Points[i].instance, (BACNET_ENGINEERING_UNITS)Points[i].units);
        Analog_Input_Present_Value_Set(Points[i].instance, Points[i].value);
        Analog_Input_Reliability_Set(
            Points[i].instance,
            Points[i].quality == 0 ? RELIABILITY_NO_FAULT_DETECTED
                                   : RELIABILITY_COMMUNICATION_FAILURE);
        Analog_Input_Out_Of_Service_Set(
            Points[i].instance, Points[i].quality != 0);
    }
    mstimer_set(&Poll_Timer, 100);
}

static void update(void *context)
{
    struct point rows[MAX_POINTS];
    unsigned i, count;
    bool valid;
    (void)context;
    if (!mstimer_expired(&Poll_Timer)) {
        return;
    }
    mstimer_reset(&Poll_Timer);
    count = load(rows);
    valid = count == Count;
    for (i = 0; valid && i < Count; i++) {
        valid = rows[i].instance == Points[i].instance &&
            rows[i].units == Points[i].units &&
            strcmp(rows[i].name, Points[i].name) == 0;
    }
    for (i = 0; i < Count; i++) {
        if (valid && rows[i].quality == 0) {
            Analog_Input_Present_Value_Set(Points[i].instance, rows[i].value);
            Analog_Input_Reliability_Set(
                Points[i].instance, RELIABILITY_NO_FAULT_DETECTED);
            Analog_Input_Out_Of_Service_Set(Points[i].instance, false);
        } else {
            Analog_Input_Reliability_Set(
                Points[i].instance, RELIABILITY_COMMUNICATION_FAILURE);
            Analog_Input_Out_Of_Service_Set(Points[i].instance, true);
        }
    }
}

int main(int argc, char **argv)
{
    unsigned i;
    char *end;
    char device_name[80];
    unsigned long device;
#if defined(RE_BACNET_SC_TLS13_ONLY)
    if (!realityengine_parent_watch()) {
        return 2;
    }
#endif

    if (argc != 3 || !getenv("BACNET_DATALINK") ||
        strcmp(getenv("BACNET_DATALINK"), "bsc") != 0 ||
        !getenv("BACNET_SC_PRIMARY_HUB_URI") ||
        !getenv("BACNET_SC_OPERATIONAL_CERTIFICATE_FILE") ||
        !getenv("BACNET_SC_ISSUER_1_CERTIFICATE_FILE") ||
        !getenv("BACNET_SC_OPERATIONAL_CERTIFICATE_PRIVATE_KEY_FILE")) {
        fprintf(stderr, "Device ID, snapshot and explicit SC PKI required\n");
        return 2;
    }
    device = strtoul(argv[1], &end, 10);
    if (!*argv[1] || *end || device >= BACNET_MAX_INSTANCE) {
        return 2;
    }
    /* Do not source upstream example scripts that permit self-signed peers. */
    if (getenv("BACNET_SC_SELFSIGNED_ENABLED") &&
        strcmp(getenv("BACNET_SC_SELFSIGNED_ENABLED"), "0") != 0) {
        fprintf(stderr, "Unsafe SC certificate bypass refused\n");
        return 2;
    }
    Snapshot = argv[2];
    Device_Set_Object_Instance_Number((uint32_t)device);
    snprintf(
        device_name, sizeof(device_name), "RealityEngine synthetic BTM %lu",
        device);
    Device_Create_Object_List_Max_Set(MAX_POINTS);
    Device_Create_Object_Type_Max_Set(8);
    bacnet_basic_init_callback_set(initialize, NULL);
    bacnet_basic_task_callback_set(update, NULL);
    bacnet_basic_init();
    Device_Object_Name_ANSI_Init(device_name);
    /* Only RP/RPM. Agentic control changes the governed simulator, never these
       remotely writable properties or device configuration. */
    for (i = 0; i < MAX_BACNET_CONFIRMED_SERVICE; i++) {
        if (i != SERVICE_CONFIRMED_READ_PROPERTY &&
            i != SERVICE_CONFIRMED_READ_PROP_MULTIPLE) {
            apdu_set_confirmed_handler(
                (BACNET_CONFIRMED_SERVICE)i, handler_unrecognized_service);
        }
    }
    dlenv_init();
    atexit(datalink_cleanup);
    bacnet_port_task_callback_set(dlenv_maintenance_timer);
    bacnet_port_init();
    for (;;) {
#if defined(RE_BACNET_SC_TLS13_ONLY)
        if (!realityengine_parent_alive()) {
            fprintf(stderr, "BACnet supervisor owner is no longer present\n");
            return 2;
        }
#endif
        bacnet_basic_task();
        bacnet_port_task();
    }
    return 0;
}
