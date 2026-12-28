/* Run the Z50II C1.03 single-slot readiness, USB wake, and cancellation code on a virtual clock. */
#include <assert.h>
#include <string.h>
#include "fenestra_text.h"
#define FX_BOOT_PAYLOAD_PATH FX_CARD_PAYLOAD_PATH
#define FX_BOOT_MISSING_ERROR UINT32_C(0x80000010)
#define FX_BOOT_LAST_DRIVE 'A'
#include <stdatomic.h>
#define FX_BOOT_ASYNC 1
#define FX_BOOT_APP_READY 20u
#define FX_BOOT_CARD_MOUNT 25u
#define FX_BOOT_WARM_RESUME_CANCEL 16u
#include "../src/card_boot_native.h"

enum { STARTED=1, SKIPPED, HANDED_OFF, READY, BARRIER_IDLE_MS=15000,
       BARRIER_HARD_MS=30000, MOUNT_MS=10000, MOUNT_CONFIRM_MS=500,
       MOUNT_CONFIRM_FAST_MS=150, MOUNT_POLL_MS=10 };
static _Atomic uint32_t control[20];
#define CTRL_W(a, off) ((_Atomic uint32_t *)((a)+(off)))
#define PHASE_R (&control[0])
#define GATE_R (&control[1])
static uint64_t fake_ms, ui_ready, mount_at, a_at, a_gone, cancel_at;
static int on, mapped;
static unsigned probes, slow=1, syncs;
static uint64_t ui_dip, file_at;
static unsigned opens[2], first_missing;
static int32_t response[2];
enum { NEVER=1000000 };

void fx_card_boot_sync_rx(uint8_t *p, uint32_t bytes) { (void)p; (void)bytes; ++syncs; }
uint32_t fx_card_boot_read_native(void *unused, int32_t fd, void *buf, uint32_t bytes, uint32_t *actual) {
    (void)unused; (void)fd; (void)buf;
    *actual = bytes;
    return 0u;
}
static uint32_t direct_read(int32_t fd, void *buf, uint32_t bytes, uint32_t *actual) {
    (void)fd; (void)buf;
    *actual = bytes > 513u && syncs == 1u ? 513u : bytes;
    return 0u;
}
uint64_t fx_card_boot_clock_ms(void *ctx) { (void)ctx; return fake_ms; }
uintptr_t fx_card_boot_active_alias(void) { return (uintptr_t)control; }
int fx_card_boot_alias_matches(uintptr_t a) { return mapped && a==(uintptr_t)control; }
int fx_card_boot_control_ready(void) { return 1; }
static uint32_t power_word(uintptr_t alias) {
    uint32_t word = on ? (1u | (1u << 25)) : 0u;
    if (alias) atomic_store_explicit(CTRL_W(alias, 68u), word, memory_order_release);
    return word;
}
#define powered() ((power_word(0u) & (1u << 25)) != 0u)
static int stock_ui_present(void) { return fake_ms>=ui_ready && fake_ms!=ui_dip; }
static int drive_ready(char drive) {
    assert(drive=='A');
    assert(on && fake_ms>=ui_ready && (control[13] & (1u<<FX_BOOT_APP_READY)));
    ++probes;
    return fake_ms>=a_at && fake_ms<a_gone;
}
int32_t fx_card_boot_open(void *ctx,const char *path,uint32_t mode) {
    FxCardBootDrive *d=ctx;
    assert(mode==FX_TEXT_READ && path[0]=='A' && path[0]==d->drive && !strcmp(path+1,&FX_BOOT_PAYLOAD_PATH[1]));
    assert(on && !(control[1]&FX_BOOT_GATE_ABORT));
    assert(control[13] & (1u<<FX_BOOT_APP_READY));
    assert((control[13] & (1u<<FX_BOOT_CARD_MOUNT)) || drive_ready(path[0]));
    ++opens[0];
    if (fake_ms<file_at) return (int32_t)FX_BOOT_MISSING_ERROR;
    if (first_missing && opens[0]==1) return (int32_t)FX_BOOT_MISSING_ERROR;
    return response[0];
}
#include "../src/platform/z50ii_c103/boot_lifecycle.h"

FxResult fx_card_boot_wait_ms(void *ctx, uint32_t ms) {
    (void)ctx;
    fake_ms+=ms*slow;
    if (mount_at && fake_ms>=mount_at) {
        control[12]=FX_BOOT_MOUNT_READY;
        control[13]|=(1u<<FX_BOOT_APP_READY)|(1u<<FX_BOOT_CARD_MOUNT);
        control[14]=1u;
        mount_at=0;
    }
    if (cancel_at && fake_ms>=cancel_at) cancel_pending_load();
    return FX_OK;
}

static FxCardBootDrive card;
static int32_t open_rc[2];
static uint32_t rounds;
static void reset(void) {
    for (unsigned i=0;i<20;++i) control[i]=0;
    control[0]=STARTED;
    control[1]=FX_BOOT_GATE_START_OPEN;
    card=(FxCardBootDrive){.drive='A',.alias=(uintptr_t)control};
    fake_ms=ui_ready=mount_at=cancel_at=probes=0;
    a_at=ui_dip=NEVER;
    a_gone=NEVER;
    file_at=0;
    first_missing=opens[0]=opens[1]=0;
    response[0]=response[1]=(int32_t)FX_BOOT_MISSING_ERROR;
    open_rc[0]=open_rc[1]=-1;
    rounds=0u;
    slow=1;
    on=mapped=1;
}

int main(void) {
    /* A 513-byte short read needs just 511 bounced bytes before direct I/O resumes. */
    static _Alignas(512) uint8_t buf[65536+1024];
    uint32_t n;
    assert(!fx_card_boot_read_chunk(direct_read,7,buf,65536,&n) && n==513 && syncs==2);
    assert(!fx_card_boot_read_chunk(direct_read,7,buf+513,65536,&n) && n==511 && syncs==2);
    assert(!fx_card_boot_read_chunk(direct_read,7,buf+1024,65536,&n) && n==65536 && syncs==4);
    assert(!fx_card_boot_read_chunk(direct_read,7,buf+513,9,&n) && n==9 && syncs==4);

    /* A mount alone cannot release Fenestra's deferred APP_READY work. */
    reset();
    assert(!record_boot_event(card.alias,FX_BOOT_CARD_MOUNT));
    assert(control[12]==FX_BOOT_MOUNT_READY);
    publish_app_ready(card.alias);
    assert(control[1]==FX_BOOT_GATE_START_OPEN);
    assert(await_card(&card)==FX_EMPTY && !probes && !opens[0] && !opens[1]);
    card.began=card.last=fake_ms;
    assert(record_boot_event(card.alias,FX_BOOT_APP_READY));
    assert(await_card(&card)==FX_OK && fake_ms==MOUNT_MS+MOUNT_CONFIRM_FAST_MS);
    control[1]|=FX_BOOT_GATE_ATTACHED;
    publish_app_ready(card.alias);
    publish_app_ready(card.alias);
    assert(control[1]==(FX_BOOT_GATE_START_OPEN|FX_BOOT_GATE_ATTACHED|8192u));

    /* USB charging can deliver APP_READY before power, then only cancel-down (16). */
    reset();
    control[0]=control[1]=0;
    assert(!dispatch_boot_event(16u));
    on=0;
    assert(dispatch_boot_event(FX_BOOT_APP_READY));
    assert(!record_boot_event(card.alias,FX_BOOT_APP_READY));
    assert(!probes && !opens[0] && !opens[1]);
    assert(!dispatch_boot_event(16u));
    on=1;
    mapped=0;
    assert(!dispatch_boot_event(16u));
    mapped=1;
    control[1]=FX_BOOT_GATE_ABORT;
    assert(!dispatch_boot_event(16u));
    control[1]=0;
    assert(dispatch_boot_event(16u));
    assert(record_boot_event(card.alias,16u));
    control[0]=STARTED;
    assert(!dispatch_boot_event(16u));
    a_at=0; response[0]=17;
    assert(await_card(&card)==FX_OK && fake_ms==500);
    assert(open_boot(&card,open_rc,&rounds)==17 && opens[0]==1 && !opens[1]);
    control[0]=READY;
    assert(!dispatch_boot_event(16u));

    /* An empty boot must not turn repeated USB notifications into more I/O. */
    reset();
    control[0]=control[1]=0;
    on=0;
    assert(!record_boot_event(card.alias,FX_BOOT_APP_READY));
    on=1;
    assert(dispatch_boot_event(16u) && record_boot_event(card.alias,16u));
    control[0]=STARTED;
    control[1]=FX_BOOT_GATE_START_OPEN;
    assert(!dispatch_boot_event(FX_BOOT_CARD_MOUNT));
    assert(!dispatch_boot_event(FX_BOOT_CARD_MOUNT));
    a_at=0;
    assert(await_card(&card)==FX_OK);
    assert(open_boot(&card,open_rc,&rounds)<0 && opens[0] && !opens[1]);
    control[1]=0;
    assert(!retry_late_mount(card.alias));
    assert(!control[0] && !control[12] && !(control[13]&(1u<<FX_BOOT_CARD_MOUNT)));
    for (unsigned i=0;i<32u;++i) assert(!dispatch_boot_event(16u));
    on=0;
    assert(dispatch_boot_event(FX_BOOT_APP_READY));
    assert(!record_boot_event(card.alias,FX_BOOT_APP_READY));
    on=1;
    assert(dispatch_boot_event(16u) && record_boot_event(card.alias,16u));
    assert(!dispatch_boot_event(16u));
    control[0]=STARTED;
    control[1]=FX_BOOT_GATE_START_OPEN;
    card.began=card.last=fake_ms;
    response[0]=17;
    assert(await_card(&card)==FX_OK && fake_ms==card.began+500);
    assert(open_boot(&card,open_rc,&rounds)==17);

    /* A power drop while polling can be retried once power returns. */
    reset();
    control[13]=1u<<FX_BOOT_APP_READY;
    control[1]=0;
    on=0;
    assert(!retry_late_mount(card.alias));
    assert(!dispatch_boot_event(16u));
    on=1;
    assert(dispatch_boot_event(16u) && record_boot_event(card.alias,16u));
    assert(!dispatch_boot_event(16u));
    assert(dispatch_boot_event(FX_BOOT_CARD_MOUNT));
    assert(record_boot_event(card.alias,FX_BOOT_CARD_MOUNT));

    /* A late mount during startup is for the existing worker; warm resume works. */
    reset();
    assert(!dispatch_boot_event(FX_BOOT_CARD_MOUNT));
    assert(control[12]==FX_BOOT_MOUNT_READY && control[14]);
    control[13]|=1u<<FX_BOOT_APP_READY;
    control[0]=READY;
    cancel_pending_load();
    on=0;
    assert(!dispatch_boot_event(16u) && control[16]);
    on=1;
    assert(dispatch_boot_event(16u));
    assert(!control[0] && !control[1] && !control[12] && !control[14] && !control[16]);
    assert(control[13]==(1u<<FX_BOOT_APP_READY));
    assert(record_boot_event(card.alias,16u));

    /* A fresh mount after shutdown must wait for a fresh APP_READY. */
    control[0]=SKIPPED;
    cancel_pending_load();
    assert(dispatch_boot_event(FX_BOOT_CARD_MOUNT));
    assert(!record_boot_event(card.alias,FX_BOOT_CARD_MOUNT));
    assert(!dispatch_boot_event(16u));
    assert(dispatch_boot_event(FX_BOOT_APP_READY));
    assert(record_boot_event(card.alias,FX_BOOT_APP_READY));

    /* An idle shutdown invalidates APP_READY even if a later cancel is powered. */
    reset();
    control[0]=control[1]=0;
    on=0;
    assert(!record_boot_event(card.alias,FX_BOOT_APP_READY));
    on=1;
    cancel_pending_load();
    assert(!dispatch_boot_event(16u));
    assert(!record_boot_event(card.alias,FX_BOOT_CARD_MOUNT));
    assert(!dispatch_boot_event(16u));
    assert(!probes && !opens[0] && !opens[1]);

    /* A latched mount cannot consume the UI stability window. */
    reset();
    control[13]=1u<<FX_BOOT_APP_READY;
    control[12]=FX_BOOT_MOUNT_READY;
    ui_ready=1600;
    assert(await_card(&card)==FX_OK && fake_ms==2100);
    assert(!control[5]);

    /* UI dip resets the 150 ms fast confirm window after explicit mount. */
    reset();
    mount_at=100; a_at=0; ui_ready=1000; ui_dip=1080;
    assert(await_card(&card)==FX_OK && fake_ms==1240);

    /* Late UI still gets full 150 ms confirm inside the 10 s MOUNT_MS budget. */
    reset();
    mount_at=100; a_at=0; ui_ready=9800;
    assert(await_card(&card)==FX_OK && fake_ms==9950);

    /* UI after 9980 ms times out at 10 s without opening any drive. */
    reset();
    mount_at=100; a_at=0; ui_ready=9980;
    assert(await_card(&card)==FX_EMPTY && !opens[0] && !opens[1] && fake_ms==10000);

    /* CARD_MOUNT at 1500 ms waits 150 ms fast confirm window. */
    reset();
    mount_at=1500;
    assert(await_card(&card)==FX_OK && fake_ms==1650 && !probes);
    reset();
    mount_at=1500; a_at=1400;
    assert(await_card(&card)==FX_OK && fake_ms==1650);

    /* Coarse delay service must not stretch confirmation excessively. */
    reset();
    mount_at=1500; slow=3;
    assert(await_card(&card)==FX_OK && fake_ms>=1620 && fake_ms<1710);

    /* APP_READY alone polls drive_ready('A'), never opens unready drive, waits 500 ms. */
    reset();
    control[13]=1u<<FX_BOOT_APP_READY;
    a_at=0;
    assert(await_card(&card)==FX_OK && fake_ms==500 && probes==1);
    a_gone=fake_ms;
    assert(open_boot(&card,open_rc,&rounds)<0 && !opens[0] && !opens[1] && fake_ms>=10000 && fake_ms<=10250);
    assert(rounds>=35u);

    /* Drive status without event 25 is polled until ready, then waits 500 ms. */
    reset();
    control[13]=1u<<FX_BOOT_APP_READY;
    a_at=900;
    assert(await_card(&card)==FX_OK && fake_ms==1400 && control[12]==FX_BOOT_MOUNT_READY);

    /* A late real mount can shorten, but never extend, an active confirmation. */
    reset();
    control[13]=1u<<FX_BOOT_APP_READY; a_at=0; mount_at=100;
    assert(await_card(&card)==FX_OK && fake_ms==250);
    reset();
    control[13]=1u<<FX_BOOT_APP_READY; a_at=0; mount_at=450;
    assert(await_card(&card)==FX_OK && fake_ms==500);

    /* A mount too late to settle must survive the worker's return to idle. */
    reset();
    control[13]=1u<<FX_BOOT_APP_READY; mount_at=9990;
    assert(await_card(&card)==FX_EMPTY && fake_ms==10000 && control[14]);
    control[1]=0;
    assert(retry_late_mount(card.alias));
    assert(control[0]==STARTED && control[1]==FX_BOOT_GATE_START_OPEN);
    assert(control[12]==FX_BOOT_MOUNT_READY && (control[13] & (1u<<FX_BOOT_CARD_MOUNT)));
    card.began=card.last=fake_ms;
    assert(await_card(&card)==FX_OK && fake_ms==10150);

    /* No card: APP_READY polls for 10 s, idle wait makes no drive query. */
    reset();
    control[13]=1u<<FX_BOOT_APP_READY;
    assert(await_card(&card)==FX_EMPTY && probes && fake_ms==10000);
    reset();
    assert(await_card(&card)==FX_EMPTY && !probes && fake_ms==10000);

    /* Power loss during await_card returns FX_EMPTY with no opens. */
    reset();
    control[13]=1u<<FX_BOOT_APP_READY; control[12]=1; on=0;
    assert(await_card(&card)==FX_EMPTY && !probes && !control[5]);

    /* Shutdown cancellation during await_card aborts immediately. */
    reset();
    control[13]=1u<<FX_BOOT_APP_READY; cancel_at=400; control[12]=1;
    assert(await_card(&card)==FX_INTERRUPTED && !control[5]);

    /* Shutdown preserves COMMITTING/COMMITTED while closing the start window. */
    reset();
    control[0]=HANDED_OFF;
    control[1]|=FX_BOOT_GATE_COMMITTING;
    cancel_pending_load();
    assert(control[1]==(FX_BOOT_GATE_START_OPEN|FX_BOOT_GATE_START_CLOSED|
                        FX_BOOT_GATE_COMMITTING|FX_BOOT_GATE_ABORT));
    assert(control[16]==1u);
    assert(!fx_boot_start_window_open(control[1]));

    reset();
    control[0]=STARTED;
    cancel_pending_load();
    assert(control[1]==(FX_BOOT_GATE_START_OPEN|FX_BOOT_GATE_START_CLOSED|FX_BOOT_GATE_ABORT));
    assert(control[16]==1u);

    /* After an empty wait the Loader is idle: shutdown clears stale events and leaves no ABORT. */
    reset();
    control[0]=0;
    control[12]=FX_BOOT_MOUNT_READY;
    control[13]=(1u<<FX_BOOT_APP_READY)|(1u<<FX_BOOT_CARD_MOUNT);
    cancel_pending_load();
    assert(control[1]==FX_BOOT_GATE_START_OPEN && control[16]==0u);
    assert(!control[12] && !control[13]);
    reset();
    mapped=0;
    cancel_pending_load();
    assert(control[1]==FX_BOOT_GATE_START_OPEN && control[16]==0u);
    /* READY/SKIPPED record seen_shutdown without touching gate bits. */
    reset();
    control[0]=READY;
    cancel_pending_load();
    assert(control[1]==FX_BOOT_GATE_START_OPEN && control[16]==1u);
    reset();
    control[0]=SKIPPED;
    cancel_pending_load();
    assert(control[1]==FX_BOOT_GATE_START_OPEN && control[16]==1u);

    /* Deadlines: 15000 ms idle, 30000 ms hard, polls refresh idle lease. */
    reset();
    fake_ms=14999; control[12]=1;
    assert(worker_mount_state(&card)==FX_CARD_MOUNT_READY);
    fake_ms=15000;
    assert(worker_mount_state(&card)==FX_CARD_MOUNT_FAILED);
    assert(control[1]&FX_BOOT_GATE_BARRIER_EXPIRED);
    reset();
    fake_ms=29999; card.last=29000; control[12]=1;
    assert(worker_mount_state(&card)==FX_CARD_MOUNT_READY);
    ++fake_ms;
    assert(worker_mount_state(&card)==FX_CARD_MOUNT_FAILED);
    assert(control[1]&FX_BOOT_GATE_ABORT);
    reset();
    control[0]=HANDED_OFF; control[12]=1;
    fake_ms=14000;
    assert(worker_mount_state(&card)==FX_CARD_MOUNT_READY);
    fake_ms=28000;
    assert(worker_mount_state(&card)==FX_CARD_MOUNT_READY);
    fake_ms=30000;
    assert(worker_mount_state(&card)==FX_CARD_MOUNT_FAILED);

    /* Slow SD cold boot on A: BOOT.BIN not readable until 3500 ms. */
    reset();
    mount_at=100; file_at=3500; response[0]=17;
    assert(await_card(&card)==FX_OK && fake_ms==250);
    assert(open_boot(&card,open_rc,&rounds)==17 && card.drive=='A');
    assert(open_rc[0]==17 && open_rc[1]==-1 && fake_ms==3550 && rounds==17u);
    assert(control[5]==FX_BOOT_STAGE_LOADER_READ);

    /* Real mount retries A with 50 ms stepped retry when first open reports missing. */
    reset();
    mount_at=100; response[0]=17; first_missing=1;
    assert(await_card(&card)==FX_OK && fake_ms==250);
    assert(open_boot(&card,open_rc,&rounds)==17 && opens[0]==2 && !opens[1] && fake_ms==300 && rounds==2u);

    /* Empty card polls until MOUNT_MS (10000 ms), returns -1, leaves stage clear. */
    reset();
    mount_at=100; a_at=0;
    assert(await_card(&card)==FX_OK && fake_ms==250);
    assert(open_boot(&card,open_rc,&rounds)<0 && fake_ms>=10000 && !control[5]);
    assert(opens[0]==rounds && !opens[1] && open_rc[0]==(int32_t)FX_BOOT_MISSING_ERROR);

    /* Power loss during open_boot stops immediately without opening. */
    reset();
    mount_at=100; a_at=0;
    assert(await_card(&card)==FX_OK);
    on=0;
    assert(open_boot(&card,open_rc,&rounds)<0 && !opens[0] && !opens[1]);

    /* Shutdown cancellation during open_boot aborts immediately. */
    reset();
    mount_at=100; a_at=0; response[0]=-1; cancel_at=280;
    assert(await_card(&card)==FX_OK && open_boot(&card,open_rc,&rounds)<0 && opens[0]==1);
    assert(control[1]&FX_BOOT_GATE_ABORT);
    return 0;
}
