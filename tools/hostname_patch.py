"""Patch ESP-VISION's MicroPython hostname setter while preserving device identity."""

from pathlib import Path


def _replace_once(source, old, new, label):
    count = source.count(old)
    if count == 0 and new in source:
        return source
    if count != 1:
        raise RuntimeError(f"{label}: expected one source anchor, found {count}")
    return source.replace(old, new, 1)


def patch_hostname(upstream_root):
    root = Path(upstream_root)

    identity_h = root / "platform/device_identity.h"
    identity_c = root / "platform/device_identity.c"
    modnetwork = root / "overlay/micropython/extmod/modnetwork.c"

    for path in (identity_h, identity_c, modnetwork):
        if not path.is_file():
            raise RuntimeError(f"Hostname patch: missing upstream source: {path}")

    header = identity_h.read_text(encoding="utf-8")
    source = identity_c.read_text(encoding="utf-8")
    network = modnetwork.read_text(encoding="utf-8")

    header = _replace_once(
        header,
        "const char *esp_vision_hostname(void);",
        "const char *esp_vision_hostname(void);\n"
        "/* Sets the RAM-only network hostname; device ID remains unchanged. */\n"
        "esp_err_t esp_vision_identity_set_hostname(const char *hostname);",
        "device_identity.h",
    )
    if '#include "esp_err.h"' not in header:
        header = _replace_once(
            header,
            '#include <stdbool.h>',
            '#include <stdbool.h>\n#include "esp_err.h"',
            "device_identity.h includes",
        )

    setter = '''
/*
 * Set a single DNS label for network discovery. This intentionally changes
 * only s_hostname: the factory-derived device ID remains immutable.
 */
esp_err_t esp_vision_identity_set_hostname(const char *hostname)
{
    if (hostname == NULL) {
        return ESP_ERR_INVALID_ARG;
    }

    size_t length = strlen(hostname);
    if (length == 0 || length > ESP_VISION_HOSTNAME_MAX) {
        return ESP_ERR_INVALID_SIZE;
    }

    if (!esp_vision_identity_init()) {
        return ESP_FAIL;
    }

    char normalized[ESP_VISION_HOSTNAME_MAX + 1];
    for (size_t i = 0; i < length; ++i) {
        unsigned char c = (unsigned char)hostname[i];
        if (c >= 'A' && c <= 'Z') {
            c = (unsigned char)(c + ('a' - 'A'));
        }
        if (!((c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '-')) {
            return ESP_ERR_INVALID_ARG;
        }
        normalized[i] = (char)c;
    }
    if (normalized[0] == '-' || normalized[length - 1] == '-') {
        return ESP_ERR_INVALID_ARG;
    }
    normalized[length] = '\\0';
    memcpy(s_hostname, normalized, length + 1);
    return ESP_OK;
}
'''
    if "esp_vision_identity_set_hostname(" not in source:
        source = source.rstrip() + "\n" + setter
    elif setter.strip() not in source:
        raise RuntimeError("device_identity.c: hostname setter exists in an unexpected form")

    old = '''mp_obj_t mod_network_hostname(size_t n_args, const mp_obj_t *args) {
    if (n_args == 0) {
        return mp_obj_new_str_from_cstr(esp_vision_hostname());
    } else {
        size_t len;
        const char *str = mp_obj_str_get_data(args[0], &len);
        const char *hostname = esp_vision_hostname();
        if (len != strlen(hostname) || memcmp(str, hostname, len) != 0) {
            mp_raise_ValueError(MP_ERROR_TEXT("hostname is defined by device identity"));
        }
        return mp_const_none;
    }
}'''
    new = '''mp_obj_t mod_network_hostname(size_t n_args, const mp_obj_t *args) {
    if (n_args == 0) {
        return mp_obj_new_str_from_cstr(esp_vision_hostname());
    }

    size_t len;
    const char *str = mp_obj_str_get_data(args[0], &len);
    if (len == 0 || len > ESP_VISION_HOSTNAME_MAX) {
        mp_raise_ValueError(MP_ERROR_TEXT("hostname must be 1..63 characters"));
    }

    char hostname[ESP_VISION_HOSTNAME_MAX + 1];
    memcpy(hostname, str, len);
    hostname[len] = '\\0';
    esp_err_t err = esp_vision_identity_set_hostname(hostname);
    if (err != ESP_OK) {
        mp_raise_ValueError(MP_ERROR_TEXT("invalid hostname: use letters, digits and hyphens; no edge hyphens"));
    }
    return mp_const_none;
}'''
    network = _replace_once(network, old, new, "modnetwork.c")

    identity_h.write_text(header, encoding="utf-8")
    identity_c.write_text(source, encoding="utf-8")
    modnetwork.write_text(network, encoding="utf-8")
    print("[hostname] MicroPython custom hostname setter installed.")
