#include "ntag.h"

#include <stdlib.h>
#include <string.h>

typedef struct {
    uint8_t last_user_page;
    uint8_t dynamic_lock_page;
    uint8_t config_page;
    uint16_t cc_bytes;
    uint8_t cc_size;
} tag_geometry;

static bool geometry(fh_tag_type type, tag_geometry *out)
{
    switch (type) {
    case FH_TAG_NTAG213: *out = (tag_geometry){39, 40, 41, 144, 0x12}; return true;
    case FH_TAG_NTAG215: *out = (tag_geometry){129, 130, 131, 496, 0x3e}; return true;
    case FH_TAG_NTAG216: *out = (tag_geometry){225, 226, 227, 872, 0x6d}; return true;
    default: return false;
    }
}

static fh_tag_type version_type(const uint8_t version[8])
{
    static const uint8_t prefix[6] = {0x00, 0x04, 0x04, 0x02, 0x01, 0x00};
    if (memcmp(version, prefix, sizeof(prefix)) || version[7] != 0x03)
        return FH_TAG_ISO14443A;
    switch (version[6]) {
    case 0x0f: return FH_TAG_NTAG213;
    case 0x11: return FH_TAG_NTAG215;
    case 0x13: return FH_TAG_NTAG216;
    default: return FH_TAG_ISO14443A;
    }
}

static bool read_data(const fh_tag_io *io, uint16_t count, uint8_t *data)
{
    uint8_t block[16];
    for (uint16_t offset = 0; offset < count; offset += 16) {
        if (!io->read4(io->context, (uint8_t)(4 + offset / 4), block)) return false;
        size_t remaining = count - offset;
        memcpy(data + offset, block, remaining < 16 ? remaining : 16);
    }
    return true;
}

static bool ndef_location(const uint8_t *data, size_t count, bool factory_213,
                          size_t *length_at, size_t *value_at, size_t *old_end)
{
    static const uint8_t control_213[5] = {0x01, 0x03, 0xa0, 0x0c, 0x34};
    size_t cursor = 0;
    if (factory_213 && count >= sizeof(control_213) &&
        memcmp(data, control_213, sizeof(control_213)) == 0)
        cursor = sizeof(control_213);
    if (cursor + 2 >= count || data[cursor++] != 0x03 ||
        data[cursor] == 0xff) return false;
    *length_at = cursor;
    size_t length = data[cursor++];
    if (length > count - cursor || cursor + length >= count ||
        data[cursor + length] != 0xfe) return false;
    *value_at = cursor;
    *old_end = cursor + length;
    return true;
}

static bool decode_uri(const uint8_t *data, size_t count, bool factory_213,
                       char uri[FH_NTAG_MAX_URI + 1])
{
    size_t length_at, value_at, old_end;
    if (!ndef_location(data, count, factory_213, &length_at, &value_at,
                       &old_end)) return false;
    size_t length = data[length_at];
    const uint8_t *record = data + value_at;
    if (length < 5 || record[0] != 0xd1 || record[1] != 1 ||
        record[2] != length - 4 || record[3] != 'U')
        return false;
    const char *prefix;
    if (record[4] == 0) prefix = "";
    else if (record[4] == 3) prefix = "http://";
    else if (record[4] == 4) prefix = "https://";
    else return false;
    size_t prefix_len = strlen(prefix);
    size_t uri_len = prefix_len + length - 5;
    if (!uri_len || uri_len > FH_NTAG_MAX_URI) return false;
    for (size_t i = 0; i < length - 5; i++)
        if (record[5 + i] < 0x21 || record[5 + i] > 0x7e) return false;
    memcpy(uri, prefix, prefix_len);
    memcpy(uri + prefix_len, record + 5, length - 5);
    uri[uri_len] = '\0';
    return true;
}

bool fh_nfc_uri_allowed(const char *origin, const char *uri)
{
    if (!origin || !uri) return false;
    size_t prefix = strlen(origin);
    if (!prefix || strncmp(uri, origin, prefix) ||
        strncmp(uri + prefix, "/qr/", 4)) return false;
    const char *code = uri + prefix + 4;
    size_t length = strlen(code);
    if (length < 3 || length > 100 || strlen(uri) > FH_NTAG_MAX_URI) return false;
    for (size_t i = 0; i < length; i++) {
        char ch = code[i];
        if (!((ch >= 'A' && ch <= 'Z') || (ch >= 'a' && ch <= 'z') ||
              (ch >= '0' && ch <= '9') || ch == '-' || ch == '_')) return false;
    }
    return true;
}

static uint32_t rotr32(uint32_t x, unsigned n)
{
    return (x >> n) | (x << (32u - n));
}

static void sha256_compress(uint32_t state[8], const uint8_t block[64])
{
    static const uint32_t k[64] = {
        0x428a2f98u, 0x71374491u, 0xb5c0fbcfu, 0xe9b5dba5u,
        0x3956c25bu, 0x59f111f1u, 0x923f82a4u, 0xab1c5ed5u,
        0xd807aa98u, 0x12835b01u, 0x243185beu, 0x550c7dc3u,
        0x72be5d74u, 0x80deb1feu, 0x9bdc06a7u, 0xc19bf174u,
        0xe49b69c1u, 0xefbe4786u, 0x0fc19dc6u, 0x240ca1ccu,
        0x2de92c6fu, 0x4a7484aau, 0x5cb0a9dcu, 0x76f988dau,
        0x983e5152u, 0xa831c66du, 0xb00327c8u, 0xbf597fc7u,
        0xc6e00bf3u, 0xd5a79147u, 0x06ca6351u, 0x14292967u,
        0x27b70a85u, 0x2e1b2138u, 0x4d2c6dfcu, 0x53380d13u,
        0x650a7354u, 0x766a0abbu, 0x81c2c92eu, 0x92722c85u,
        0xa2bfe8a1u, 0xa81a664bu, 0xc24b8b70u, 0xc76c51a3u,
        0xd192e819u, 0xd6990624u, 0xf40e3585u, 0x106aa070u,
        0x19a4c116u, 0x1e376c08u, 0x2748774cu, 0x34b0bcb5u,
        0x391c0cb3u, 0x4ed8aa4au, 0x5b9cca4fu, 0x682e6ff3u,
        0x748f82eeu, 0x78a5636fu, 0x84c87814u, 0x8cc70208u,
        0x90befffau, 0xa4506cebu, 0xbef9a3f7u, 0xc67178f2u,
    };
    uint32_t w[64];
    for (int i = 0; i < 16; i++) {
        w[i] = ((uint32_t)block[i * 4] << 24) |
               ((uint32_t)block[i * 4 + 1] << 16) |
               ((uint32_t)block[i * 4 + 2] << 8) |
               (uint32_t)block[i * 4 + 3];
    }
    for (int i = 16; i < 64; i++) {
        uint32_t s0 = rotr32(w[i - 15], 7) ^ rotr32(w[i - 15], 18) ^ (w[i - 15] >> 3);
        uint32_t s1 = rotr32(w[i - 2], 17) ^ rotr32(w[i - 2], 19) ^ (w[i - 2] >> 10);
        w[i] = w[i - 16] + s0 + w[i - 7] + s1;
    }
    uint32_t a = state[0], b = state[1], c = state[2], d = state[3];
    uint32_t e = state[4], f = state[5], g = state[6], h = state[7];
    for (int i = 0; i < 64; i++) {
        uint32_t S1 = rotr32(e, 6) ^ rotr32(e, 11) ^ rotr32(e, 25);
        uint32_t ch = (e & f) ^ ((~e) & g);
        uint32_t temp1 = h + S1 + ch + k[i] + w[i];
        uint32_t S0 = rotr32(a, 2) ^ rotr32(a, 13) ^ rotr32(a, 22);
        uint32_t maj = (a & b) ^ (a & c) ^ (b & c);
        uint32_t temp2 = S0 + maj;
        h = g; g = f; f = e; e = d + temp1;
        d = c; c = b; b = a; a = temp1 + temp2;
    }
    state[0] += a; state[1] += b; state[2] += c; state[3] += d;
    state[4] += e; state[5] += f; state[6] += g; state[7] += h;
}

static void sha256(const uint8_t *msg, size_t len, uint8_t out[32])
{
    uint32_t state[8] = {
        0x6a09e667u, 0xbb67ae85u, 0x3c6ef372u, 0xa54ff53au,
        0x510e527fu, 0x9b05688cu, 0x1f83d9abu, 0x5be0cd19u,
    };
    size_t offset = 0;
    while (len - offset >= 64) {
        sha256_compress(state, msg + offset);
        offset += 64;
    }
    uint8_t tail[128];
    memset(tail, 0, sizeof(tail));
    size_t rem = len - offset;
    if (rem) memcpy(tail, msg + offset, rem);
    tail[rem] = 0x80;
    size_t total = (rem < 56) ? 64 : 128;
    uint64_t bits = (uint64_t)len * 8u;
    for (int i = 0; i < 8; i++)
        tail[total - 1 - i] = (uint8_t)(bits >> (i * 8));
    sha256_compress(state, tail);
    if (total == 128) sha256_compress(state, tail + 64);
    for (int i = 0; i < 8; i++) {
        out[i * 4] = (uint8_t)(state[i] >> 24);
        out[i * 4 + 1] = (uint8_t)(state[i] >> 16);
        out[i * 4 + 2] = (uint8_t)(state[i] >> 8);
        out[i * 4 + 3] = (uint8_t)state[i];
    }
}

static void hmac_sha256(const uint8_t *key, size_t key_len,
                        const uint8_t *msg, size_t msg_len,
                        uint8_t out[32])
{
    uint8_t k_block[64];
    memset(k_block, 0, sizeof(k_block));
    if (key_len > 64) sha256(key, key_len, k_block);
    else memcpy(k_block, key, key_len);
    uint8_t inner[64 + 64];
    if (msg_len > 64) return; /* All HKDF inputs here are <= 40 bytes. */
    for (int i = 0; i < 64; i++) inner[i] = k_block[i] ^ 0x36u;
    memcpy(inner + 64, msg, msg_len);
    uint8_t inner_hash[32];
    sha256(inner, 64 + msg_len, inner_hash);
    uint8_t outer[64 + 32];
    for (int i = 0; i < 64; i++) outer[i] = k_block[i] ^ 0x5cu;
    memcpy(outer + 64, inner_hash, 32);
    sha256(outer, sizeof(outer), out);
}

void fh_bambu_derive_keys(const uint8_t uid[4], uint8_t keys[16][6])
{
    /* Bambu Lab MIFARE Classic 1K Key A derivation (HKDF-SHA256, RFC 5869). */
    static const uint8_t salt[16] = {
        0x9a, 0x75, 0x9c, 0xf2, 0xc4, 0xf7, 0xca, 0xff,
        0x22, 0xc0, 0xb9, 0xb8, 0x9b, 0xf4, 0xc6, 0xa8,
    };
    static const uint8_t info[7] = {'R', 'F', 'I', 'D', '-', 'A', 0x00};
    uint8_t prk[32];
    hmac_sha256(salt, sizeof(salt), uid, 4, prk);
    uint8_t okm[96];
    uint8_t prev[32];
    for (uint8_t counter = 1; counter <= 3; counter++) {
        uint8_t buf[32 + 7 + 1];
        size_t pos = 0;
        if (counter > 1) {
            memcpy(buf, prev, 32);
            pos = 32;
        }
        memcpy(buf + pos, info, sizeof(info));
        pos += sizeof(info);
        buf[pos++] = counter;
        hmac_sha256(prk, sizeof(prk), buf, pos, prev);
        memcpy(okm + (size_t)(counter - 1) * 32, prev, 32);
    }
    for (int sector = 0; sector < 16; sector++)
        memcpy(keys[sector], okm + (size_t)sector * 6, 6);
}

static void read_mifare_bambu(const fh_tag_io *io, fh_tag_info *info)
{
    /* Read sectors 0..4 (blocks 0..19, 320 bytes): covers variant/material ID,
     * filament type, detailed type, RGBA colour, weight, diameter, temps, and
     * secondary colour block 16. Sector trailers (block 3 of each sector) are
     * left zeroed so keys are never exported. */
    uint8_t keys[16][6];
    fh_bambu_derive_keys(info->uid, keys);
    memset(info->data, 0, 20 * 16);
    for (uint8_t sector = 0; sector < 5; sector++) {
        uint8_t base = (uint8_t)(sector * 4);
        if (!io->mifare_auth(io->context, info->uid, base, keys[sector])) {
            /* Sectors 0 and 1 are mandatory for a valid Bambu Lab spool tag. */
            if (sector < 2) {
                memset(info->data, 0, 20 * 16);
                info->data_len = 0;
                return;
            }
            break;
        }
        for (uint8_t offset = 0; offset < 3; offset++) {
            uint8_t block_num = (uint8_t)(base + offset);
            if (!io->read4(io->context, block_num, info->data + (size_t)block_num * 16)) {
                if (sector < 2) {
                    memset(info->data, 0, 20 * 16);
                    info->data_len = 0;
                    return;
                }
                info->data_len = (uint16_t)(sector * 4 * 16);
                return;
            }
        }
    }
    info->data_len = 20 * 16;
}

static void read_blocks(const fh_tag_io *io, fh_tag_info *info)
{
    /* NFC-V memory is read block by block until the tag reports its end. */
    uint8_t block[4];
    for (unsigned index = 0; index < 256 && info->data_len + 4u <= FH_NTAG_MAX_DATA; index++) {
        if (!io->read_block(io->context, info->uid, (uint8_t)index, block)) break;
        memcpy(info->data + info->data_len, block, 4);
        info->data_len += 4;
    }
}

bool fh_tag_read(const fh_tag_io *io, fh_tag_info *info)
{
    if (!io || !info || !io->select || !io->version || !io->read4) return false;
    memset(info, 0, sizeof(*info));
    if (!io->select(io->context, info->uid, &info->uid_len,
                    &info->type, &info->collision)) return false;
    if (info->collision) return true;
    if (info->type == FH_TAG_ISO15693) {
        if (info->uid_len == 8 && io->read_block) read_blocks(io, info);
        return true;
    }
    if (info->type == FH_TAG_MIFARE_CLASSIC_1K) {
        if (info->uid_len == 4 && io->mifare_auth) read_mifare_bambu(io, info);
        return true;
    }
    if (info->type != FH_TAG_ISO14443A || info->uid_len != 7) return true;
    uint8_t version[8];
    if (!io->version(io->context, version)) return true;
    info->type = version_type(version);
    tag_geometry tag;
    if (!geometry(info->type, &tag)) return true;
    /* The whole user memory is reported: some formats (TigerTag) keep their
     * data there without an NDEF message. */
    if (!read_data(io, tag.cc_bytes, info->data)) return true;
    info->data_len = tag.cc_bytes;
    uint8_t cc[16];
    if (!io->read4(io->context, 2, cc) ||
        cc[4] != 0xe1 || cc[5] != 0x10 || cc[6] != tag.cc_size)
        return true;
    size_t length_at, value_at, old_end;
    info->ndef_known = ndef_location(info->data, tag.cc_bytes,
                                     info->type == FH_TAG_NTAG213, &length_at,
                                     &value_at, &old_end);
    if (info->ndef_known)
        info->uri_known = decode_uri(info->data, tag.cc_bytes,
                                     info->type == FH_TAG_NTAG213, info->uri);
    return true;
}

static bool same_tag(const fh_tag_io *io, const uint8_t *expected, size_t length)
{
    uint8_t uid[10];
    size_t seen = 0;
    fh_tag_type type = FH_TAG_NONE;
    bool collision = false;
    return io->select(io->context, uid, &seen, &type, &collision) &&
           !collision && type == FH_TAG_ISO14443A && seen == length &&
           memcmp(uid, expected, length) == 0;
}

static bool write_verified(const fh_tag_io *io, const uint8_t *uid, size_t uid_len,
                           uint8_t page, const uint8_t bytes[4])
{
    uint8_t readback[16];
    return same_tag(io, uid, uid_len) &&
           io->write_page(io->context, page, bytes) &&
           io->read4(io->context, page, readback) &&
           memcmp(readback, bytes, 4) == 0;
}

bool fh_tag_write_uri(const fh_tag_io *io, const char *origin,
                      const uint8_t *expected_uid, size_t expected_uid_len,
                      const char *uri)
{
    if (!io || !io->select || !io->version || !io->read4 || !io->write_page ||
        !expected_uid || expected_uid_len != 7 || !fh_nfc_uri_allowed(origin, uri) ||
        !same_tag(io, expected_uid, expected_uid_len)) return false;
    uint8_t version[8];
    if (!io->version(io->context, version)) return false;
    tag_geometry tag;
    if (!geometry(version_type(version), &tag)) return false;
    uint8_t protected_before[16], config_before[16];
    if (!io->read4(io->context, 2, protected_before) ||
        !io->read4(io->context, tag.dynamic_lock_page, config_before)) return false;
    if (protected_before[2] || protected_before[3] ||
        protected_before[4] != 0xe1 || protected_before[5] != 0x10 ||
        protected_before[6] != tag.cc_size || protected_before[7] != 0x00 ||
        config_before[0] || config_before[1] || config_before[2] ||
        (config_before[4] & 0xc0) || config_before[7] != 0xff ||
        config_before[8] != 0x00) return false;
    uint8_t *original = malloc(tag.cc_bytes);
    uint8_t *desired = malloc(tag.cc_bytes);
    if (!original || !desired) { free(original); free(desired); return false; }
    bool okay = false;
    do {
        if (!read_data(io, tag.cc_bytes, original)) break;
        memcpy(desired, original, tag.cc_bytes);
        size_t length_at, value_at, old_end;
        if (!ndef_location(original, tag.cc_bytes,
                           version_type(version) == FH_TAG_NTAG213,
                           &length_at, &value_at,
                           &old_end)) break;
        if (length_at / 4 != value_at / 4) break;
        size_t uri_len = strlen(uri);
        size_t record_len = uri_len + 5;
        if (record_len > 254 || record_len + value_at >= tag.cc_bytes) break;
        size_t new_end = value_at + record_len;
        size_t end = old_end > new_end ? old_end : new_end;
        memset(desired + value_at, 0, end - value_at + 1);
        desired[length_at] = (uint8_t)record_len;
        desired[value_at] = 0xd1;
        desired[value_at + 1] = 1;
        desired[value_at + 2] = (uint8_t)(uri_len + 1);
        desired[value_at + 3] = 'U';
        desired[value_at + 4] = 0;
        memcpy(desired + value_at + 5, uri, uri_len);
        desired[new_end] = 0xfe;
        size_t stage_page = length_at / 4;
        uint8_t staged[4];
        memcpy(staged, original + stage_page * 4, 4);
        staged[length_at % 4] = 0;
        staged[value_at % 4] = 0xfe;
        if (!write_verified(io, expected_uid, expected_uid_len,
                            (uint8_t)(4 + stage_page), staged)) break;
        bool failed = false;
        for (size_t page = value_at / 4; page <= end / 4; page++) {
            if (page == stage_page ||
                memcmp(original + page * 4, desired + page * 4, 4) == 0)
                continue;
            if (!write_verified(io, expected_uid, expected_uid_len,
                                (uint8_t)(4 + page), desired + page * 4)) {
                failed = true;
                break;
            }
        }
        if (failed) break;
        if (!write_verified(io, expected_uid, expected_uid_len,
                            (uint8_t)(4 + stage_page), desired + stage_page * 4)) break;
        uint8_t protected_after[16], config_after[16];
        if (!same_tag(io, expected_uid, expected_uid_len) ||
            !io->read4(io->context, 2, protected_after) ||
            !io->read4(io->context, tag.dynamic_lock_page, config_after) ||
            memcmp(protected_before, protected_after, 8) ||
            memcmp(config_before, config_after, 9) ||
            !read_data(io, tag.cc_bytes, original) ||
            memcmp(original, desired, tag.cc_bytes)) break;
        okay = true;
    } while (false);
    free(original);
    free(desired);
    return okay;
}
