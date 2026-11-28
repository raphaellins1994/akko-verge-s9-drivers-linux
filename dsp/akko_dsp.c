/*
 * Akko Verge S9 / S9 Ultra Real-Time Audio DSP LADSPA Plugin
 *
 * Clean-room open-source C implementation providing:
 *  1) akko_output_dsp (Stereo -> Stereo):
 *     - Pre-amplifier (-10..+20 dB)
 *     - 10-band Graphic EQ (31, 63, 125, 250, 500, 1k, 2k, 4k, 8k, 16k Hz)
 *     - 8-slot Parametric Biquad Filter Bank (LS, PK, HS, LP, HP, BP, NO)
 *     - 7.1 Virtual Surround Spatializer (M/S widening + Schroeder room acoustics
 *       for Studio/Cinema/Concert Hall/Arena + L/R Channel Balance)
 *     - Transparent soft limiter
 *
 *  2) akko_mic_dsp (Mono -> Mono):
 *     - Mic Pre-amplifier (-10..+20 dB)
 *     - Smooth Envelope Noise Gate (-60..-10 dB with hysteresis)
 *     - 4-slot Parametric Biquad Filter Bank
 *     - Real-time Voice Modulator (Hann-windowed dual-tap pitch shifter,
 *       formant spectral tilt/resonator, and Robot ring-modulator)
 *
 * License: GPL-3.0-or-later
 */

#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>

#ifndef M_PI
#define M_PI 3.14159265358979323846
#endif

/* Minimal self-contained LADSPA 1.1 ABI header (no external dev headers needed) */
typedef float LADSPA_Data;
typedef int LADSPA_Properties;
typedef int LADSPA_PortDescriptor;
typedef int LADSPA_PortRangeHintDescriptor;
typedef void *LADSPA_Handle;

#define LADSPA_PROPERTY_HARD_RT_CAPABLE 0x4
#define LADSPA_PORT_INPUT   0x1
#define LADSPA_PORT_OUTPUT  0x2
#define LADSPA_PORT_CONTROL 0x4
#define LADSPA_PORT_AUDIO   0x8

#define LADSPA_HINT_BOUNDED_BELOW   0x1
#define LADSPA_HINT_BOUNDED_ABOVE   0x2
#define LADSPA_HINT_TOGGLED         0x4
#define LADSPA_HINT_LOGARITHMIC     0x10
#define LADSPA_HINT_INTEGER         0x20
#define LADSPA_HINT_DEFAULT_MASK    0x3C0
#define LADSPA_HINT_DEFAULT_MINIMUM 0x40
#define LADSPA_HINT_DEFAULT_MIDDLE  0xC0
#define LADSPA_HINT_DEFAULT_0       0x200
#define LADSPA_HINT_DEFAULT_1       0x240

typedef struct _LADSPA_PortRangeHint {
    LADSPA_PortRangeHintDescriptor HintDescriptor;
    LADSPA_Data LowerBound;
    LADSPA_Data UpperBound;
} LADSPA_PortRangeHint;

typedef struct _LADSPA_Descriptor {
    unsigned long UniqueID;
    const char *Label;
    LADSPA_Properties Properties;
    const char *Name;
    const char *Maker;
    const char *Copyright;
    unsigned long PortCount;
    const LADSPA_PortDescriptor *PortDescriptors;
    const char *const *PortNames;
    const LADSPA_PortRangeHint *PortRangeHints;
    void *ImplementationData;
    LADSPA_Handle (*instantiate)(const struct _LADSPA_Descriptor *Descriptor,
                                 unsigned long SampleRate);
    void (*connect_port)(LADSPA_Handle Instance, unsigned long Port,
                         LADSPA_Data *DataLocation);
    void (*activate)(LADSPA_Handle Instance);
    void (*run)(LADSPA_Handle Instance, unsigned long SampleCount);
    void (*run_adding)(LADSPA_Handle Instance, unsigned long SampleCount);
    void (*set_run_adding_gain)(LADSPA_Handle Instance, LADSPA_Data Gain);
    void (*deactivate)(LADSPA_Handle Instance);
    void (*cleanup)(LADSPA_Handle Instance);
} LADSPA_Descriptor;

/* ========================== Biquad Filter ========================== */

enum FilterType {
    FT_LS = 0,
    FT_PK = 1,
    FT_HS = 2,
    FT_LP = 3,
    FT_HP = 4,
    FT_BP = 5,
    FT_NO = 6
};

typedef struct {
    double b0, b1, b2, a1, a2;
    double z1, z2;
    /* Cached params for dirty check */
    int last_type;
    float last_freq;
    float last_gain;
    float last_q;
} Biquad;

static inline void biquad_reset(Biquad *b) {
    b->z1 = 0.0;
    b->z2 = 0.0;
    b->b0 = 1.0; b->b1 = 0.0; b->b2 = 0.0;
    b->a1 = 0.0; b->a2 = 0.0;
    b->last_type = -1;
    b->last_freq = -1.0f;
    b->last_gain = -999.0f;
    b->last_q = -1.0f;
}

static void biquad_update(Biquad *b, int type, float freq, float gain_db, float q, double fs) {
    if (b->last_type == type && fabsf(b->last_freq - freq) < 0.01f &&
        fabsf(b->last_gain - gain_db) < 0.005f && fabsf(b->last_q - q) < 0.005f) {
        return;
    }
    b->last_type = type;
    b->last_freq = freq;
    b->last_gain = gain_db;
    b->last_q = q;

    if (freq < 10.0f) freq = 10.0f;
    if (freq > (float)(fs * 0.48)) freq = (float)(fs * 0.48);
    if (q < 0.1f) q = 0.1f;
    if (q > 18.0f) q = 18.0f;

    double w0 = 2.0 * M_PI * (double)freq / fs;
    double cosw = cos(w0);
    double sinw = sin(w0);
    double alpha = sinw / (2.0 * (double)q);
    double A = pow(10.0, (double)gain_db / 40.0);
    double b0 = 1.0, b1 = 0.0, b2 = 0.0, a0 = 1.0, a1 = 0.0, a2 = 0.0;

    switch (type) {
    case FT_PK:
        if (fabs((double)gain_db) < 0.01) {
            b->b0 = 1.0; b->b1 = 0.0; b->b2 = 0.0; b->a1 = 0.0; b->a2 = 0.0;
            return;
        }
        b0 = 1.0 + alpha * A;
        b1 = -2.0 * cosw;
        b2 = 1.0 - alpha * A;
        a0 = 1.0 + alpha / A;
        a1 = -2.0 * cosw;
        a2 = 1.0 - alpha / A;
        break;
    case FT_LS: {
        double sq = 2.0 * sqrt(A) * alpha;
        b0 = A * ((A + 1.0) - (A - 1.0) * cosw + sq);
        b1 = 2.0 * A * ((A - 1.0) - (A + 1.0) * cosw);
        b2 = A * ((A + 1.0) - (A - 1.0) * cosw - sq);
        a0 = (A + 1.0) + (A - 1.0) * cosw + sq;
        a1 = -2.0 * ((A - 1.0) + (A + 1.0) * cosw);
        a2 = (A + 1.0) + (A - 1.0) * cosw - sq;
        break;
    }
    case FT_HS: {
        double sq = 2.0 * sqrt(A) * alpha;
        b0 = A * ((A + 1.0) + (A - 1.0) * cosw + sq);
        b1 = -2.0 * A * ((A - 1.0) + (A + 1.0) * cosw);
        b2 = A * ((A + 1.0) + (A - 1.0) * cosw - sq);
        a0 = (A + 1.0) - (A - 1.0) * cosw + sq;
        a1 = 2.0 * ((A - 1.0) - (A + 1.0) * cosw);
        a2 = (A + 1.0) - (A - 1.0) * cosw - sq;
        break;
    }
    case FT_LP:
        b0 = (1.0 - cosw) * 0.5;
        b1 = 1.0 - cosw;
        b2 = (1.0 - cosw) * 0.5;
        a0 = 1.0 + alpha;
        a1 = -2.0 * cosw;
        a2 = 1.0 - alpha;
        break;
    case FT_HP:
        b0 = (1.0 + cosw) * 0.5;
        b1 = -(1.0 + cosw);
        b2 = (1.0 + cosw) * 0.5;
        a0 = 1.0 + alpha;
        a1 = -2.0 * cosw;
        a2 = 1.0 - alpha;
        break;
    case FT_BP:
        b0 = alpha;
        b1 = 0.0;
        b2 = -alpha;
        a0 = 1.0 + alpha;
        a1 = -2.0 * cosw;
        a2 = 1.0 - alpha;
        break;
    case FT_NO:
        b0 = 1.0;
        b1 = -2.0 * cosw;
        b2 = 1.0;
        a0 = 1.0 + alpha;
        a1 = -2.0 * cosw;
        a2 = 1.0 - alpha;
        break;
    default:
        break;
    }

    b->b0 = b0 / a0;
    b->b1 = b1 / a0;
    b->b2 = b2 / a0;
    b->a1 = a1 / a0;
    b->a2 = a2 / a0;
}

static inline double biquad_process(Biquad *b, double x) {
    double y = b->b0 * x + b->z1;
    b->z1 = b->b1 * x - b->a1 * y + b->z2;
    b->z2 = b->b2 * x - b->a2 * y;
    /* Denormal guard */
    if (fabs(b->z1) < 1e-24) b->z1 = 0.0;
    if (fabs(b->z2) < 1e-24) b->z2 = 0.0;
    return y;
}

static inline float soft_limit(double x) {
    if (x > 0.92) return (float)(0.92 + 0.08 * tanh((x - 0.92) * 8.0));
    if (x < -0.92) return (float)(-0.92 + 0.08 * tanh((x + 0.92) * 8.0));
    return (float)x;
}

/* ==================== PLUGIN 1: OUTPUT DSP ==================== */
/*
 * Port layout (60 ports total):
 *  0: in_l      (audio in)
 *  1: in_r      (audio in)
 *  2: out_l     (audio out)
 *  3: out_r     (audio out)
 *  4: preamp_en (0/1)
 *  5: preamp_db (-10..+20)
 *  6: eq_en     (0/1)
 *  7..16: eq_band_0..9 (-12..+12 dB at 31,63,125,250,500,1k,2k,4k,8k,16k)
 * 17: surround_en   (0/1)
 * 18: surround_env  (0=Studio, 1=Cinema, 2=Concert Hall, 3=Arena)
 * 19: surround_int  (0..100 %)
 * 20: balance       (-100..+100)
 * 21..60: 8 parametric filters x 5 params (en, type, freq, gain, q)
 */

#define OUT_NUM_EQ 10
#define OUT_NUM_FILTERS 8
#define OUT_PORT_COUNT (21 + OUT_NUM_FILTERS * 5)

static const float EQ_FREQS[OUT_NUM_EQ] = {
    31.0f, 63.0f, 125.0f, 250.0f, 500.0f,
    1000.0f, 2000.0f, 4000.0f, 8000.0f, 16000.0f
};

/* Multi-room Schroeder + pre-delay spatial reverb for 7.1 acoustic environments */
#define COMB_COUNT 4
#define AP_COUNT 2
#define MAX_COMB_LEN 8192
#define MAX_AP_LEN 2048
#define MAX_PREDELAY_LEN 4096

typedef struct {
    float buf[MAX_COMB_LEN];
    int len;
    int idx;
    float lp;
} CombFilter;

typedef struct {
    float buf[MAX_AP_LEN];
    int len;
    int idx;
} AllpassFilter;

typedef struct {
    double fs;
    LADSPA_Data *ports[OUT_PORT_COUNT];
    Biquad eq_l[OUT_NUM_EQ];
    Biquad eq_r[OUT_NUM_EQ];
    Biquad filt_l[OUT_NUM_FILTERS];
    Biquad filt_r[OUT_NUM_FILTERS];
    Biquad room_tone_l;
    Biquad room_tone_r;
    CombFilter comb_l[COMB_COUNT];
    CombFilter comb_r[COMB_COUNT];
    AllpassFilter ap_l[AP_COUNT];
    AllpassFilter ap_r[AP_COUNT];
    float predelay_l[MAX_PREDELAY_LEN];
    float predelay_r[MAX_PREDELAY_LEN];
    int pd_idx;
    int pd_len;
    int last_env;
} AkkoOutputDSP;

static void configure_reverb_env(AkkoOutputDSP *d, int env) {
    /* Distinct room delay profiles (ms) for Studio, Cinema, Concert Hall, Arena */
    static const float comb_ms[4][COMB_COUNT] = {
        {13.5f, 16.2f, 19.1f, 22.4f},  /* 0: Studio (tight booth) */
        {26.0f, 30.8f, 35.4f, 40.2f},  /* 1: Cinema (warm theater) */
        {43.0f, 49.5f, 56.2f, 63.8f},  /* 2: Concert Hall (spacious hall) */
        {64.0f, 74.5f, 85.0f, 96.5f},  /* 3: Arena (massive stadium) */
    };
    static const float ap_ms[4][AP_COUNT] = {
        {4.2f,  7.8f},
        {6.5f, 12.6f},
        {9.4f, 17.8f},
        {12.5f, 24.0f},
    };
    static const float predelay_ms[4] = {2.0f, 12.0f, 24.0f, 42.0f};
    static const float stereo_spread_ms[4] = {0.8f, 1.5f, 2.4f, 3.6f};

    if (env < 0) env = 0;
    if (env > 3) env = 3;
    if (d->last_env == env) return;
    d->last_env = env;

    for (int i = 0; i < COMB_COUNT; i++) {
        int ll = (int)(comb_ms[env][i] * 0.001 * d->fs);
        int lr = (int)((comb_ms[env][i] + stereo_spread_ms[env]) * 0.001 * d->fs);
        if (ll < 32) ll = 32;
        if (lr < 32) lr = 32;
        if (ll >= MAX_COMB_LEN) ll = MAX_COMB_LEN - 1;
        if (lr >= MAX_COMB_LEN) lr = MAX_COMB_LEN - 1;
        d->comb_l[i].len = ll;
        d->comb_r[i].len = lr;
        d->comb_l[i].idx %= ll;
        d->comb_r[i].idx %= lr;
    }
    for (int i = 0; i < AP_COUNT; i++) {
        int ll = (int)(ap_ms[env][i] * 0.001 * d->fs);
        int lr = (int)((ap_ms[env][i] + 0.9f) * 0.001 * d->fs);
        if (ll < 16) ll = 16;
        if (lr < 16) lr = 16;
        if (ll >= MAX_AP_LEN) ll = MAX_AP_LEN - 1;
        if (lr >= MAX_AP_LEN) lr = MAX_AP_LEN - 1;
        d->ap_l[i].len = ll;
        d->ap_r[i].len = lr;
        d->ap_l[i].idx %= ll;
        d->ap_r[i].idx %= lr;
    }
    int pd = (int)(predelay_ms[env] * 0.001 * d->fs);
    if (pd < 1) pd = 1;
    if (pd >= MAX_PREDELAY_LEN) pd = MAX_PREDELAY_LEN - 1;
    d->pd_len = pd;
    d->pd_idx %= pd;

    /* Per-environment subtle acoustic coloration on wet signal */
    if (env == 0) {
        biquad_update(&d->room_tone_l, FT_PK, 2500.0f, 1.0f, 0.9f, d->fs);
        biquad_update(&d->room_tone_r, FT_PK, 2500.0f, 1.0f, 0.9f, d->fs);
    } else if (env == 1) {
        /* Cinema: warm sub/low-mid weight */
        biquad_update(&d->room_tone_l, FT_LS, 140.0f, 3.5f, 0.7f, d->fs);
        biquad_update(&d->room_tone_r, FT_LS, 140.0f, 3.5f, 0.7f, d->fs);
    } else if (env == 2) {
        /* Concert Hall: open airy sheen */
        biquad_update(&d->room_tone_l, FT_HS, 3200.0f, 2.5f, 0.7f, d->fs);
        biquad_update(&d->room_tone_r, FT_HS, 3200.0f, 2.5f, 0.7f, d->fs);
    } else {
        /* Arena: bright echoing upper-mid projection */
        biquad_update(&d->room_tone_l, FT_PK, 1800.0f, 3.0f, 0.8f, d->fs);
        biquad_update(&d->room_tone_r, FT_PK, 1800.0f, 3.0f, 0.8f, d->fs);
    }
}

static void init_reverb(AkkoOutputDSP *d) {
    memset(d->comb_l, 0, sizeof(d->comb_l));
    memset(d->comb_r, 0, sizeof(d->comb_r));
    memset(d->ap_l, 0, sizeof(d->ap_l));
    memset(d->ap_r, 0, sizeof(d->ap_r));
    memset(d->predelay_l, 0, sizeof(d->predelay_l));
    memset(d->predelay_r, 0, sizeof(d->predelay_r));
    biquad_reset(&d->room_tone_l);
    biquad_reset(&d->room_tone_r);
    d->pd_idx = 0;
    d->pd_len = 64;
    d->last_env = -1;
    configure_reverb_env(d, 1);
}

static inline float process_comb(CombFilter *c, float in, float fb, float damp) {
    float out = c->buf[c->idx];
    c->lp = out * (1.0f - damp) + c->lp * damp;
    if (fabsf(c->lp) < 1e-20f) c->lp = 0.0f;
    c->buf[c->idx] = in + c->lp * fb;
    c->idx++;
    if (c->idx >= c->len) c->idx = 0;
    return out;
}

static inline float process_ap(AllpassFilter *a, float in) {
    float bufout = a->buf[a->idx];
    float out = -in + bufout;
    a->buf[a->idx] = in + bufout * 0.5f;
    a->idx++;
    if (a->idx >= a->len) a->idx = 0;
    return out;
}

static LADSPA_Handle out_instantiate(const LADSPA_Descriptor *desc, unsigned long sr) {
    (void)desc;
    AkkoOutputDSP *d = (AkkoOutputDSP *)calloc(1, sizeof(AkkoOutputDSP));
    if (!d) return NULL;
    d->fs = (double)(sr > 0 ? sr : 48000);
    for (int i = 0; i < OUT_NUM_EQ; i++) {
        biquad_reset(&d->eq_l[i]);
        biquad_reset(&d->eq_r[i]);
    }
    for (int i = 0; i < OUT_NUM_FILTERS; i++) {
        biquad_reset(&d->filt_l[i]);
        biquad_reset(&d->filt_r[i]);
    }
    init_reverb(d);
    return (LADSPA_Handle)d;
}

static void out_connect_port(LADSPA_Handle inst, unsigned long port, LADSPA_Data *loc) {
    AkkoOutputDSP *d = (AkkoOutputDSP *)inst;
    if (port < OUT_PORT_COUNT) d->ports[port] = loc;
}

static void out_activate(LADSPA_Handle inst) {
    AkkoOutputDSP *d = (AkkoOutputDSP *)inst;
    for (int i = 0; i < OUT_NUM_EQ; i++) {
        biquad_reset(&d->eq_l[i]);
        biquad_reset(&d->eq_r[i]);
    }
    for (int i = 0; i < OUT_NUM_FILTERS; i++) {
        biquad_reset(&d->filt_l[i]);
        biquad_reset(&d->filt_r[i]);
    }
    init_reverb(d);
}

static inline float port_val(LADSPA_Data *p, float def) {
    return p ? *p : def;
}

static void out_run(LADSPA_Handle inst, unsigned long n) {
    AkkoOutputDSP *d = (AkkoOutputDSP *)inst;
    const LADSPA_Data *in_l = d->ports[0];
    const LADSPA_Data *in_r = d->ports[1];
    LADSPA_Data *out_l = d->ports[2];
    LADSPA_Data *out_r = d->ports[3];
    if (!in_l || !in_r || !out_l || !out_r) return;

    int preamp_en = port_val(d->ports[4], 0.0f) >= 0.5f;
    float preamp_db = port_val(d->ports[5], 0.0f);
    double preamp_lin = preamp_en ? pow(10.0, (double)preamp_db / 20.0) : 1.0;

    int eq_en = port_val(d->ports[6], 0.0f) >= 0.5f;
    if (eq_en) {
        for (int i = 0; i < OUT_NUM_EQ; i++) {
            float g = port_val(d->ports[7 + i], 0.0f);
            biquad_update(&d->eq_l[i], FT_PK, EQ_FREQS[i], g, 1.41f, d->fs);
            biquad_update(&d->eq_r[i], FT_PK, EQ_FREQS[i], g, 1.41f, d->fs);
        }
    }

    int active_f[OUT_NUM_FILTERS];
    for (int i = 0; i < OUT_NUM_FILTERS; i++) {
        int base = 21 + i * 5;
        active_f[i] = port_val(d->ports[base], 0.0f) >= 0.5f;
        if (active_f[i]) {
            int ftype = (int)lrintf(port_val(d->ports[base + 1], 1.0f));
            float freq = port_val(d->ports[base + 2], 1000.0f);
            float gain = port_val(d->ports[base + 3], 0.0f);
            float q = port_val(d->ports[base + 4], 1.0f);
            biquad_update(&d->filt_l[i], ftype, freq, gain, q, d->fs);
            biquad_update(&d->filt_r[i], ftype, freq, gain, q, d->fs);
        }
    }

    int sur_en = port_val(d->ports[17], 0.0f) >= 0.5f;
    int sur_env = (int)lrintf(port_val(d->ports[18], 1.0f));
    float sur_int = port_val(d->ports[19], 70.0f) * 0.01f;
    if (sur_int < 0.0f) sur_int = 0.0f;
    if (sur_int > 1.0f) sur_int = 1.0f;
    float bal = port_val(d->ports[20], 0.0f) * 0.01f; /* -1..+1 */
    if (bal < -1.0f) bal = -1.0f;
    if (bal > 1.0f) bal = 1.0f;

    /* Distinct acoustic profiles: Studio, Cinema, Concert Hall, Arena */
    static const float env_fb[4]   = {0.48f, 0.74f, 0.84f, 0.90f};
    static const float env_damp[4] = {0.76f, 0.54f, 0.32f, 0.18f};
    static const float env_wet[4]  = {0.16f, 0.34f, 0.50f, 0.66f};
    static const float env_wid[4]  = {1.15f, 1.45f, 1.75f, 2.00f};
    if (sur_env < 0) sur_env = 0;
    if (sur_env > 3) sur_env = 3;
    if (sur_en) {
        configure_reverb_env(d, sur_env);
    }

    float fb = env_fb[sur_env];
    float damp = env_damp[sur_env];
    float wet = env_wet[sur_env] * sur_int;
    float dry = 1.0f - 0.12f * wet;
    float width = 1.0f + (env_wid[sur_env] - 1.0f) * sur_int;

    double gain_l = bal > 0.0f ? (1.0 - (double)bal) : 1.0;
    double gain_r = bal < 0.0f ? (1.0 + (double)bal) : 1.0;

    for (unsigned long s = 0; s < n; s++) {
        double l = (double)in_l[s] * preamp_lin;
        double r = (double)in_r[s] * preamp_lin;

        if (eq_en) {
            for (int i = 0; i < OUT_NUM_EQ; i++) {
                l = biquad_process(&d->eq_l[i], l);
                r = biquad_process(&d->eq_r[i], r);
            }
        }

        for (int i = 0; i < OUT_NUM_FILTERS; i++) {
            if (active_f[i]) {
                l = biquad_process(&d->filt_l[i], l);
                r = biquad_process(&d->filt_r[i], r);
            }
        }

        if (sur_en) {
            /* Mid/Side soundstage widening */
            double mid = 0.5 * (l + r);
            double side = 0.5 * (l - r) * (double)width;
            double wl = mid + side;
            double wr = mid - side;

            /* Pre-delay line for authentic room size perception */
            float pd_l = d->predelay_l[d->pd_idx];
            float pd_r = d->predelay_r[d->pd_idx];
            d->predelay_l[d->pd_idx] = (float)(l * 0.45 + r * 0.18);
            d->predelay_r[d->pd_idx] = (float)(r * 0.45 + l * 0.18);
            d->pd_idx++;
            if (d->pd_idx >= d->pd_len) d->pd_idx = 0;

            /* Stereo-decorrelated Schroeder room reflections */
            float rl = 0.0f, rr = 0.0f;
            for (int c = 0; c < COMB_COUNT; c++) {
                rl += process_comb(&d->comb_l[c], pd_l, fb, damp);
                rr += process_comb(&d->comb_r[c], pd_r, fb, damp);
            }
            for (int a = 0; a < AP_COUNT; a++) {
                rl = process_ap(&d->ap_l[a], rl);
                rr = process_ap(&d->ap_r[a], rr);
            }
            double wet_l = biquad_process(&d->room_tone_l, (double)rl * 0.45);
            double wet_r = biquad_process(&d->room_tone_r, (double)rr * 0.45);
            l = wl * (double)dry + wet_l * (double)wet;
            r = wr * (double)dry + wet_r * (double)wet;
        }

        l *= gain_l;
        r *= gain_r;

        out_l[s] = soft_limit(l);
        out_r[s] = soft_limit(r);
    }
}

static void out_cleanup(LADSPA_Handle inst) {
    free(inst);
}

/* ==================== PLUGIN 2: MIC DSP ==================== */
/*
 * Port layout (32 ports total):
 *  0: in_m           (audio in)
 *  1: out_m          (audio out)
 *  2: preamp_en      (0/1)
 *  3: preamp_db      (-10..+20)
 *  4: gate_en        (0/1)
 *  5: gate_thresh_db (-60..-10)
 *  6: vmod_en        (0/1)
 *  7: vmod_pitch     (0.4..3.0)
 *  8: vmod_formant   (0.25..2.0)
 *  9: vmod_preserve  (0/1)
 * 10: vmod_robot     (0/1)
 * 11: level_out_db   (control output: live RMS dB -80..0)
 * 12..31: 4 parametric filters x 5 params (en, type, freq, gain, q)
 */

#define MIC_NUM_FILTERS 4
#define MIC_PORT_COUNT (12 + MIC_NUM_FILTERS * 5)
#define PITCH_BUF_SIZE 8192
#define PITCH_BUF_MASK (PITCH_BUF_SIZE - 1)

typedef struct {
    double fs;
    LADSPA_Data *ports[MIC_PORT_COUNT];
    Biquad filt[MIC_NUM_FILTERS];
    Biquad formant_f1;
    Biquad formant_f2;
    /* Noise gate state */
    float env;
    float gate_gain;
    /* Granular Hann-windowed pitch shifter */
    float ring[PITCH_BUF_SIZE];
    int write_pos;
    double phase;
    double robot_phase;
} AkkoMicDSP;

static LADSPA_Handle mic_instantiate(const LADSPA_Descriptor *desc, unsigned long sr) {
    (void)desc;
    AkkoMicDSP *d = (AkkoMicDSP *)calloc(1, sizeof(AkkoMicDSP));
    if (!d) return NULL;
    d->fs = (double)(sr > 0 ? sr : 48000);
    for (int i = 0; i < MIC_NUM_FILTERS; i++) biquad_reset(&d->filt[i]);
    biquad_reset(&d->formant_f1);
    biquad_reset(&d->formant_f2);
    d->gate_gain = 1.0f;
    return (LADSPA_Handle)d;
}

static void mic_connect_port(LADSPA_Handle inst, unsigned long port, LADSPA_Data *loc) {
    AkkoMicDSP *d = (AkkoMicDSP *)inst;
    if (port < MIC_PORT_COUNT) d->ports[port] = loc;
}

static void mic_activate(LADSPA_Handle inst) {
    AkkoMicDSP *d = (AkkoMicDSP *)inst;
    for (int i = 0; i < MIC_NUM_FILTERS; i++) biquad_reset(&d->filt[i]);
    biquad_reset(&d->formant_f1);
    biquad_reset(&d->formant_f2);
    memset(d->ring, 0, sizeof(d->ring));
    d->write_pos = 0;
    d->phase = 0.0;
    d->robot_phase = 0.0;
    d->env = 0.0f;
    d->gate_gain = 1.0f;
}

static inline float ring_read_interp(const float *ring, double pos) {
    while (pos < 0.0) pos += PITCH_BUF_SIZE;
    while (pos >= PITCH_BUF_SIZE) pos -= PITCH_BUF_SIZE;
    int i0 = (int)pos;
    int i1 = (i0 + 1) & PITCH_BUF_MASK;
    float frac = (float)(pos - (double)i0);
    return ring[i0] * (1.0f - frac) + ring[i1] * frac;
}

static void mic_run(LADSPA_Handle inst, unsigned long n) {
    AkkoMicDSP *d = (AkkoMicDSP *)inst;
    const LADSPA_Data *in = d->ports[0];
    LADSPA_Data *out = d->ports[1];
    if (!in || !out) return;

    int preamp_en = port_val(d->ports[2], 0.0f) >= 0.5f;
    float preamp_db = port_val(d->ports[3], 0.0f);
    double preamp_lin = preamp_en ? pow(10.0, (double)preamp_db / 20.0) : 1.0;

    int gate_en = port_val(d->ports[4], 0.0f) >= 0.5f;
    float gate_thresh_db = port_val(d->ports[5], -40.0f);
    float gate_open_lin = powf(10.0f, gate_thresh_db / 20.0f);
    float gate_close_lin = powf(10.0f, (gate_thresh_db - 4.0f) / 20.0f);

    int vmod_en = port_val(d->ports[6], 0.0f) >= 0.5f;
    float pitch = port_val(d->ports[7], 1.0f);
    float formant = port_val(d->ports[8], 1.0f);
    int robot = port_val(d->ports[10], 0.0f) >= 0.5f;
    if (pitch < 0.4f) pitch = 0.4f;
    if (pitch > 3.0f) pitch = 3.0f;
    if (formant < 0.25f) formant = 0.25f;
    if (formant > 2.0f) formant = 2.0f;

    int active_f[MIC_NUM_FILTERS];
    for (int i = 0; i < MIC_NUM_FILTERS; i++) {
        int base = 12 + i * 5;
        active_f[i] = port_val(d->ports[base], 0.0f) >= 0.5f;
        if (active_f[i]) {
            int ftype = (int)lrintf(port_val(d->ports[base + 1], 1.0f));
            float freq = port_val(d->ports[base + 2], 1000.0f);
            float gain = port_val(d->ports[base + 3], 0.0f);
            float q = port_val(d->ports[base + 4], 1.0f);
            biquad_update(&d->filt[i], ftype, freq, gain, q, d->fs);
        }
    }

    /* Formant shaping filters when voice modulation is active */
    if (vmod_en && fabsf(formant - 1.0f) > 0.03f) {
        float f_shift_gain = (formant - 1.0f) * 6.5f;
        if (f_shift_gain > 9.0f) f_shift_gain = 9.0f;
        if (f_shift_gain < -9.0f) f_shift_gain = -9.0f;
        biquad_update(&d->formant_f1, FT_LS, 320.0f, -f_shift_gain * 0.7f, 0.8f, d->fs);
        biquad_update(&d->formant_f2, FT_PK, 1600.0f * formant, f_shift_gain, 1.2f, d->fs);
    }

    float atk_coeff = expf(-1.0f / (float)(0.004 * d->fs));
    float rel_coeff = expf(-1.0f / (float)(0.090 * d->fs));
    float env_coeff = expf(-1.0f / (float)(0.015 * d->fs));

    /* Pitch shifter window ~42 ms */
    double win_len = d->fs * 0.042;
    if (win_len > 3000.0) win_len = 3000.0;
    double phase_inc = (1.0 - (double)pitch) / win_len;
    double robot_inc = 2.0 * M_PI * 75.0 / d->fs;

    double sum_sq = 0.0;

    for (unsigned long s = 0; s < n; s++) {
        double x = (double)in[s] * preamp_lin;
        float ax = (float)fabs(x);
        d->env = d->env * env_coeff + ax * (1.0f - env_coeff);
        sum_sq += x * x;

        if (gate_en) {
            float target = d->gate_gain > 0.5f
                ? (d->env >= gate_close_lin ? 1.0f : 0.0f)
                : (d->env >= gate_open_lin ? 1.0f : 0.0f);
            float c = target > d->gate_gain ? atk_coeff : rel_coeff;
            d->gate_gain = c * d->gate_gain + (1.0f - c) * target;
            x *= (double)d->gate_gain;
        }

        for (int i = 0; i < MIC_NUM_FILTERS; i++) {
            if (active_f[i]) {
                x = biquad_process(&d->filt[i], x);
            }
        }

        /* Always feed ring buffer so toggling vmod is click-free */
        d->ring[d->write_pos] = (float)x;
        if (vmod_en) {
            if (fabsf(pitch - 1.0f) > 0.01f) {
                double p1 = d->phase;
                double p2 = p1 + 0.5;
                if (p2 >= 1.0) p2 -= 1.0;

                double d1 = p1 * win_len;
                double d2 = p2 * win_len;
                float s1 = ring_read_interp(d->ring, (double)d->write_pos - d1);
                float s2 = ring_read_interp(d->ring, (double)d->write_pos - d2);
                float w1 = 0.5f * (1.0f - cosf((float)(2.0 * M_PI * p1)));
                float w2 = 0.5f * (1.0f - cosf((float)(2.0 * M_PI * p2)));
                x = (double)(s1 * w1 + s2 * w2);

                d->phase += phase_inc;
                while (d->phase >= 1.0) d->phase -= 1.0;
                while (d->phase < 0.0) d->phase += 1.0;
            }
            if (fabsf(formant - 1.0f) > 0.03f) {
                x = biquad_process(&d->formant_f1, x);
                x = biquad_process(&d->formant_f2, x);
            }
            if (robot) {
                double carrier = sin(d->robot_phase);
                d->robot_phase += robot_inc;
                if (d->robot_phase >= 2.0 * M_PI) d->robot_phase -= 2.0 * M_PI;
                x = x * (0.35 + 0.65 * carrier);
            }
        }
        d->write_pos = (d->write_pos + 1) & PITCH_BUF_MASK;

        out[s] = soft_limit(x);
    }

    if (d->ports[11] && n > 0) {
        double rms = sqrt(sum_sq / (double)n);
        float db = rms > 1e-5 ? (float)(20.0 * log10(rms)) : -80.0f;
        *d->ports[11] = db;
    }
}

static void mic_cleanup(LADSPA_Handle inst) {
    free(inst);
}

/* ==================== LADSPA DESCRIPTORS ==================== */

static LADSPA_Descriptor *g_out_desc = NULL;
static LADSPA_Descriptor *g_mic_desc = NULL;

static void set_port(LADSPA_PortDescriptor *pd, const char **pn, LADSPA_PortRangeHint *ph,
                     int idx, LADSPA_PortDescriptor desc, const char *name,
                     LADSPA_PortRangeHintDescriptor hdesc, float lo, float hi) {
    pd[idx] = desc;
    pn[idx] = name;
    ph[idx].HintDescriptor = hdesc;
    ph[idx].LowerBound = lo;
    ph[idx].UpperBound = hi;
}

static char g_out_fnames[OUT_NUM_FILTERS][5][24];
static char g_mic_fnames[MIC_NUM_FILTERS][5][24];

static void build_descriptors(void) {
    if (g_out_desc) return;

    /* Output DSP descriptor */
    g_out_desc = (LADSPA_Descriptor *)calloc(1, sizeof(LADSPA_Descriptor));
    LADSPA_PortDescriptor *opd = (LADSPA_PortDescriptor *)calloc(OUT_PORT_COUNT, sizeof(LADSPA_PortDescriptor));
    const char **opn = (const char **)calloc(OUT_PORT_COUNT, sizeof(char *));
    LADSPA_PortRangeHint *oph = (LADSPA_PortRangeHint *)calloc(OUT_PORT_COUNT, sizeof(LADSPA_PortRangeHint));

    set_port(opd, opn, oph, 0, LADSPA_PORT_INPUT | LADSPA_PORT_AUDIO, "in_l", 0, 0, 0);
    set_port(opd, opn, oph, 1, LADSPA_PORT_INPUT | LADSPA_PORT_AUDIO, "in_r", 0, 0, 0);
    set_port(opd, opn, oph, 2, LADSPA_PORT_OUTPUT | LADSPA_PORT_AUDIO, "out_l", 0, 0, 0);
    set_port(opd, opn, oph, 3, LADSPA_PORT_OUTPUT | LADSPA_PORT_AUDIO, "out_r", 0, 0, 0);
    set_port(opd, opn, oph, 4, LADSPA_PORT_INPUT | LADSPA_PORT_CONTROL, "preamp_en", LADSPA_HINT_TOGGLED | LADSPA_HINT_DEFAULT_0, 0, 1);
    set_port(opd, opn, oph, 5, LADSPA_PORT_INPUT | LADSPA_PORT_CONTROL, "preamp_db", LADSPA_HINT_BOUNDED_BELOW | LADSPA_HINT_BOUNDED_ABOVE | LADSPA_HINT_DEFAULT_0, -10.0f, 20.0f);
    set_port(opd, opn, oph, 6, LADSPA_PORT_INPUT | LADSPA_PORT_CONTROL, "eq_en", LADSPA_HINT_TOGGLED | LADSPA_HINT_DEFAULT_1, 0, 1);

    static const char *eq_names[OUT_NUM_EQ] = {
        "eq_31", "eq_63", "eq_125", "eq_250", "eq_500",
        "eq_1000", "eq_2000", "eq_4000", "eq_8000", "eq_16000"
    };
    for (int i = 0; i < OUT_NUM_EQ; i++) {
        set_port(opd, opn, oph, 7 + i, LADSPA_PORT_INPUT | LADSPA_PORT_CONTROL, eq_names[i],
                 LADSPA_HINT_BOUNDED_BELOW | LADSPA_HINT_BOUNDED_ABOVE | LADSPA_HINT_DEFAULT_0, -12.0f, 12.0f);
    }
    set_port(opd, opn, oph, 17, LADSPA_PORT_INPUT | LADSPA_PORT_CONTROL, "surround_en", LADSPA_HINT_TOGGLED | LADSPA_HINT_DEFAULT_0, 0, 1);
    set_port(opd, opn, oph, 18, LADSPA_PORT_INPUT | LADSPA_PORT_CONTROL, "surround_env", LADSPA_HINT_BOUNDED_BELOW | LADSPA_HINT_BOUNDED_ABOVE | LADSPA_HINT_INTEGER | LADSPA_HINT_DEFAULT_1, 0, 3);
    set_port(opd, opn, oph, 19, LADSPA_PORT_INPUT | LADSPA_PORT_CONTROL, "surround_int", LADSPA_HINT_BOUNDED_BELOW | LADSPA_HINT_BOUNDED_ABOVE | LADSPA_HINT_DEFAULT_MIDDLE, 0.0f, 100.0f);
    set_port(opd, opn, oph, 20, LADSPA_PORT_INPUT | LADSPA_PORT_CONTROL, "balance", LADSPA_HINT_BOUNDED_BELOW | LADSPA_HINT_BOUNDED_ABOVE | LADSPA_HINT_DEFAULT_0, -100.0f, 100.0f);

    for (int i = 0; i < OUT_NUM_FILTERS; i++) {
        int b = 21 + i * 5;
        snprintf(g_out_fnames[i][0], 24, "f%d_en", i);
        snprintf(g_out_fnames[i][1], 24, "f%d_type", i);
        snprintf(g_out_fnames[i][2], 24, "f%d_freq", i);
        snprintf(g_out_fnames[i][3], 24, "f%d_gain", i);
        snprintf(g_out_fnames[i][4], 24, "f%d_q", i);
        set_port(opd, opn, oph, b + 0, LADSPA_PORT_INPUT | LADSPA_PORT_CONTROL, g_out_fnames[i][0], LADSPA_HINT_TOGGLED | LADSPA_HINT_DEFAULT_0, 0, 1);
        set_port(opd, opn, oph, b + 1, LADSPA_PORT_INPUT | LADSPA_PORT_CONTROL, g_out_fnames[i][1], LADSPA_HINT_BOUNDED_BELOW | LADSPA_HINT_BOUNDED_ABOVE | LADSPA_HINT_INTEGER | LADSPA_HINT_DEFAULT_1, 0, 6);
        set_port(opd, opn, oph, b + 2, LADSPA_PORT_INPUT | LADSPA_PORT_CONTROL, g_out_fnames[i][2], LADSPA_HINT_BOUNDED_BELOW | LADSPA_HINT_BOUNDED_ABOVE | LADSPA_HINT_LOGARITHMIC | LADSPA_HINT_DEFAULT_MIDDLE, 20.0f, 20000.0f);
        set_port(opd, opn, oph, b + 3, LADSPA_PORT_INPUT | LADSPA_PORT_CONTROL, g_out_fnames[i][3], LADSPA_HINT_BOUNDED_BELOW | LADSPA_HINT_BOUNDED_ABOVE | LADSPA_HINT_DEFAULT_0, -20.0f, 20.0f);
        set_port(opd, opn, oph, b + 4, LADSPA_PORT_INPUT | LADSPA_PORT_CONTROL, g_out_fnames[i][4], LADSPA_HINT_BOUNDED_BELOW | LADSPA_HINT_BOUNDED_ABOVE | LADSPA_HINT_DEFAULT_1, 0.1f, 10.0f);
    }

    g_out_desc->UniqueID = 9368701;
    g_out_desc->Label = "akko_output_dsp";
    g_out_desc->Properties = LADSPA_PROPERTY_HARD_RT_CAPABLE;
    g_out_desc->Name = "Akko Verge S9 Output DSP";
    g_out_desc->Maker = "Akko Verge S9 Linux Contributors";
    g_out_desc->Copyright = "GPL-3.0-or-later";
    g_out_desc->PortCount = OUT_PORT_COUNT;
    g_out_desc->PortDescriptors = opd;
    g_out_desc->PortNames = opn;
    g_out_desc->PortRangeHints = oph;
    g_out_desc->instantiate = out_instantiate;
    g_out_desc->connect_port = out_connect_port;
    g_out_desc->activate = out_activate;
    g_out_desc->run = out_run;
    g_out_desc->cleanup = out_cleanup;

    /* Mic DSP descriptor */
    g_mic_desc = (LADSPA_Descriptor *)calloc(1, sizeof(LADSPA_Descriptor));
    LADSPA_PortDescriptor *mpd = (LADSPA_PortDescriptor *)calloc(MIC_PORT_COUNT, sizeof(LADSPA_PortDescriptor));
    const char **mpn = (const char **)calloc(MIC_PORT_COUNT, sizeof(char *));
    LADSPA_PortRangeHint *mph = (LADSPA_PortRangeHint *)calloc(MIC_PORT_COUNT, sizeof(LADSPA_PortRangeHint));

    set_port(mpd, mpn, mph, 0, LADSPA_PORT_INPUT | LADSPA_PORT_AUDIO, "in_m", 0, 0, 0);
    set_port(mpd, mpn, mph, 1, LADSPA_PORT_OUTPUT | LADSPA_PORT_AUDIO, "out_m", 0, 0, 0);
    set_port(mpd, mpn, mph, 2, LADSPA_PORT_INPUT | LADSPA_PORT_CONTROL, "preamp_en", LADSPA_HINT_TOGGLED | LADSPA_HINT_DEFAULT_0, 0, 1);
    set_port(mpd, mpn, mph, 3, LADSPA_PORT_INPUT | LADSPA_PORT_CONTROL, "preamp_db", LADSPA_HINT_BOUNDED_BELOW | LADSPA_HINT_BOUNDED_ABOVE | LADSPA_HINT_DEFAULT_0, -10.0f, 20.0f);
    set_port(mpd, mpn, mph, 4, LADSPA_PORT_INPUT | LADSPA_PORT_CONTROL, "gate_en", LADSPA_HINT_TOGGLED | LADSPA_HINT_DEFAULT_0, 0, 1);
    set_port(mpd, mpn, mph, 5, LADSPA_PORT_INPUT | LADSPA_PORT_CONTROL, "gate_thresh_db", LADSPA_HINT_BOUNDED_BELOW | LADSPA_HINT_BOUNDED_ABOVE | LADSPA_HINT_DEFAULT_MIDDLE, -60.0f, -10.0f);
    set_port(mpd, mpn, mph, 6, LADSPA_PORT_INPUT | LADSPA_PORT_CONTROL, "vmod_en", LADSPA_HINT_TOGGLED | LADSPA_HINT_DEFAULT_0, 0, 1);
    set_port(mpd, mpn, mph, 7, LADSPA_PORT_INPUT | LADSPA_PORT_CONTROL, "vmod_pitch", LADSPA_HINT_BOUNDED_BELOW | LADSPA_HINT_BOUNDED_ABOVE | LADSPA_HINT_DEFAULT_1, 0.4f, 3.0f);
    set_port(mpd, mpn, mph, 8, LADSPA_PORT_INPUT | LADSPA_PORT_CONTROL, "vmod_formant", LADSPA_HINT_BOUNDED_BELOW | LADSPA_HINT_BOUNDED_ABOVE | LADSPA_HINT_DEFAULT_1, 0.25f, 2.0f);
    set_port(mpd, mpn, mph, 9, LADSPA_PORT_INPUT | LADSPA_PORT_CONTROL, "vmod_preserve", LADSPA_HINT_TOGGLED | LADSPA_HINT_DEFAULT_1, 0, 1);
    set_port(mpd, mpn, mph, 10, LADSPA_PORT_INPUT | LADSPA_PORT_CONTROL, "vmod_robot", LADSPA_HINT_TOGGLED | LADSPA_HINT_DEFAULT_0, 0, 1);
    set_port(mpd, mpn, mph, 11, LADSPA_PORT_OUTPUT | LADSPA_PORT_CONTROL, "level_out_db", LADSPA_HINT_BOUNDED_BELOW | LADSPA_HINT_BOUNDED_ABOVE, -80.0f, 0.0f);

    for (int i = 0; i < MIC_NUM_FILTERS; i++) {
        int b = 12 + i * 5;
        snprintf(g_mic_fnames[i][0], 24, "f%d_en", i);
        snprintf(g_mic_fnames[i][1], 24, "f%d_type", i);
        snprintf(g_mic_fnames[i][2], 24, "f%d_freq", i);
        snprintf(g_mic_fnames[i][3], 24, "f%d_gain", i);
        snprintf(g_mic_fnames[i][4], 24, "f%d_q", i);
        set_port(mpd, mpn, mph, b + 0, LADSPA_PORT_INPUT | LADSPA_PORT_CONTROL, g_mic_fnames[i][0], LADSPA_HINT_TOGGLED | LADSPA_HINT_DEFAULT_0, 0, 1);
        set_port(mpd, mpn, mph, b + 1, LADSPA_PORT_INPUT | LADSPA_PORT_CONTROL, g_mic_fnames[i][1], LADSPA_HINT_BOUNDED_BELOW | LADSPA_HINT_BOUNDED_ABOVE | LADSPA_HINT_INTEGER | LADSPA_HINT_DEFAULT_1, 0, 6);
        set_port(mpd, mpn, mph, b + 2, LADSPA_PORT_INPUT | LADSPA_PORT_CONTROL, g_mic_fnames[i][2], LADSPA_HINT_BOUNDED_BELOW | LADSPA_HINT_BOUNDED_ABOVE | LADSPA_HINT_LOGARITHMIC | LADSPA_HINT_DEFAULT_MIDDLE, 20.0f, 20000.0f);
        set_port(mpd, mpn, mph, b + 3, LADSPA_PORT_INPUT | LADSPA_PORT_CONTROL, g_mic_fnames[i][3], LADSPA_HINT_BOUNDED_BELOW | LADSPA_HINT_BOUNDED_ABOVE | LADSPA_HINT_DEFAULT_0, -20.0f, 20.0f);
        set_port(mpd, mpn, mph, b + 4, LADSPA_PORT_INPUT | LADSPA_PORT_CONTROL, g_mic_fnames[i][4], LADSPA_HINT_BOUNDED_BELOW | LADSPA_HINT_BOUNDED_ABOVE | LADSPA_HINT_DEFAULT_1, 0.1f, 10.0f);
    }

    g_mic_desc->UniqueID = 9368702;
    g_mic_desc->Label = "akko_mic_dsp";
    g_mic_desc->Properties = LADSPA_PROPERTY_HARD_RT_CAPABLE;
    g_mic_desc->Name = "Akko Verge S9 Microphone DSP";
    g_mic_desc->Maker = "Akko Verge S9 Linux Contributors";
    g_mic_desc->Copyright = "GPL-3.0-or-later";
    g_mic_desc->PortCount = MIC_PORT_COUNT;
    g_mic_desc->PortDescriptors = mpd;
    g_mic_desc->PortNames = mpn;
    g_mic_desc->PortRangeHints = mph;
    g_mic_desc->instantiate = mic_instantiate;
    g_mic_desc->connect_port = mic_connect_port;
    g_mic_desc->activate = mic_activate;
    g_mic_desc->run = mic_run;
    g_mic_desc->cleanup = mic_cleanup;
}

const LADSPA_Descriptor *ladspa_descriptor(unsigned long index) {
    build_descriptors();
    if (index == 0) return g_out_desc;
    if (index == 1) return g_mic_desc;
    return NULL;
}
