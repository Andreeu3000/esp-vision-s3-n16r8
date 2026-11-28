from pathlib import Path
from usb_hid_patch import patch_usb_tree
from hostname_patch import patch_hostname
import sys

root = Path(sys.argv[1])

# PATCH_MICROPYTHON_CUSTOM_HOSTNAME
patch_hostname(root)
p = root / "platform/usb_auto_download.c"
s = p.read_text()

include = '#include "usb_auto_download.h"\n'
if '#include "boardconfig.h"' not in s:
    assert include in s
    s = s.replace(
        include,
        include + '#include "boardconfig.h"\n'
        '#ifndef ESP_VISION_ENABLE_USB_SERIAL_JTAG\n'
        '#define ESP_VISION_ENABLE_USB_SERIAL_JTAG (0)\n'
        '#endif\n',
        1
    )

old = """#if CONFIG_IDF_TARGET_ESP32S3
        /* S3's USB ROM hand-off needs persistence before the reboot. */
        usb_usj_mode();
        int persist_ret = usb_dc_prepare_persist();
        if (persist_ret != 0) {
            USB_AUTO_DOWNLOAD_LOG("usb persistence prepare failed=%d", persist_ret);
        }
        chip_usb_set_persist_flags(USBDC_BOOT_DFU);
#endif"""

new = old.replace(
    "#if CONFIG_IDF_TARGET_ESP32S3",
    "#if CONFIG_IDF_TARGET_ESP32S3 && ESP_VISION_ENABLE_USB_SERIAL_JTAG",
    1
)

if old in s:
    s = s.replace(old, new, 1)
elif new not in s:
    raise RuntimeError(
        "No se encontró el bloque USB original ni el ya parcheado."
    )

p.write_text(s)
print("Parche USB aplicado o ya estaba aplicado.")

# PATCH: include boardconfig.h in ev_stdio.c
# This makes ESP_VISION_EV_MUX_DEFAULT_ENABLED board-specific.
repo_root = Path(__file__).resolve().parents[1]
upstream = Path(sys.argv[1])

board_cfg = repo_root / "boards/ESP32_S3_N16R8/boardconfig.h"
assert board_cfg.exists(), "No existe boardconfig.h de la placa"

board_text = board_cfg.read_text()
assert "#define ESP_VISION_EV_MUX_DEFAULT_ENABLED (0)" in board_text, \
    "EV-MUX no está desactivado en boardconfig.h"

ev_stdio = upstream / "platform/ev_stdio.c"
source = ev_stdio.read_text()

anchor = '#include "ev_stdio.h"\n'
include = '#include "boardconfig.h"\n'

if include not in source:
    assert anchor in source, "No se encontró el include de ev_stdio.h"
    source = source.replace(anchor, anchor + include, 1)

ev_stdio.write_text(source)
print("Configuración de placa conectada correctamente a ev_stdio.c")

# PATCH: instalar lector QR secundario Quirc para ESP32-S3.
from shutil import copy2, copytree

repo_root = Path(__file__).resolve().parents[1]
quirc_upstream = Path(sys.argv[1])

source_modules = repo_root / "modules"
source_component = repo_root / "components/s3_quirc"

assert (source_modules / "py_quirc.c").is_file()
assert (source_modules / "quirc/decode.c").is_file()
assert (source_modules / "quirc/quirc.h").is_file()
assert (source_modules / "quirc/LICENSE").is_file()
assert (source_component / "CMakeLists.txt").is_file()
assert (source_component / "include/s3_quirc.h").is_file()

copytree(
    source_modules / "quirc",
    quirc_upstream / "modules/quirc",
    dirs_exist_ok=True
)

copy2(
    source_modules / "py_quirc.c",
    quirc_upstream / "modules/py_quirc.c"
)

copytree(
    source_component,
    quirc_upstream / "components/s3_quirc",
    dirs_exist_ok=True
)

print("Fuentes y componente Quirc instalados.")

cmake_file = quirc_upstream / "micropython.cmake"
cmake = cmake_file.read_text()

def remove_marked_block(content, marker):
    while marker in content:
        start = content.index(marker)
        end = content.find("\nendif()", start)

        if end < 0:
            raise RuntimeError(
                f"No se encontró endif() para el bloque: {marker}"
            )

        end += len("\nendif()")
        content = content[:start] + content[end:]

    return content


# Eliminar las versiones anteriores del parche, incluso si estaban
# colocadas en el lugar incorrecto.
cmake = remove_marked_block(
    cmake,
    "# ESP-VISION secondary Quirc reader (S3 only)."
)

cmake = remove_marked_block(
    cmake,
    "# Link ESP-VISION secondary Quirc component (S3 only)."
)

# Añadir el binding directamente al target INTERFACE del usermod.
# usermod_gather_sources() recogerá esta fuente para compilación y QSTR.
source_block = """
# ESP-VISION secondary Quirc reader (S3 only).
if(IDF_TARGET STREQUAL "esp32s3")
    target_sources(usermod_esp_vision_platform INTERFACE
        ${ESP_VISION_ROOT}/modules/py_quirc.c
    )

    target_include_directories(usermod_esp_vision_platform INTERFACE
        ${ESP_VISION_ROOT}/components/s3_quirc/include
        ${ESP_VISION_ROOT}/modules/quirc
    )

    list(APPEND IDF_COMPONENTS s3_quirc)
endif()
"""

anchor = "target_link_libraries(usermod INTERFACE usermod_esp_vision_platform)"

if cmake.count(anchor) != 1:
    raise RuntimeError(
        "No se encontró exactamente una declaración del enlace usermod."
    )

cmake = cmake.replace(
    anchor,
    source_block + "\n" + anchor,
    1
)

cmake_file.write_text(cmake)

print("Binding py_quirc.c añadido al target usermod.")
print("Componente s3_quirc añadido a IDF_COMPONENTS.")
print("QSTR gestionado por el mecanismo estándar de MicroPython.")

# Compatibilidad MicroPython NimBLE con ESP-IDF 5.5.x.
idf_ext_path = root / "idf_ext.py"
idf_ext_text = idf_ext_path.read_text()

marker = "# ESP-VISION: patch MicroPython NimBLE symbols for ESP-IDF 5.5.\n"
needle = "            selected = prepare_micropython_tree(board)\n"

injected = '''            # ESP-VISION: patch MicroPython NimBLE symbols for ESP-IDF 5.5.
            if idf_version().startswith("5.5"):
                nimble_c = os.path.join(
                    mp_build_dir(),
                    "extmod", "nimble", "modbluetooth_nimble.c"
                )

                with open(nimble_c, encoding="utf-8") as f:
                    nimble_text = f.read()

                declarations = (
                    "    extern uint16_t ble_hs_max_attrs;\\n",
                    "    extern uint16_t ble_hs_max_services;\\n",
                    "    extern uint16_t ble_hs_max_client_configs;\\n",
                )

                found = [item in nimble_text for item in declarations]

                if any(found) and not all(found):
                    raise FatalError(
                        "NimBLE: declaraciones extern incompletas; "
                        "no se aplica el parche."
                    )

                if all(found):
                    for item in declarations:
                        nimble_text = nimble_text.replace(item, "", 1)

                    # ESP-IDF 5.5: los contadores GATT son macros
                    # que acceden al contexto interno de NimBLE.
                    # Inicializar NimBLE antes de reiniciarlos.
                    init_start = nimble_text.find(
                        "int mp_bluetooth_init(void) {"
                    )
                    deinit_start = nimble_text.find(
                        "int mp_bluetooth_deinit(void) {",
                        init_start
                    )

                    if init_start < 0 or deinit_start < 0:
                        raise RuntimeError(
                            "No se encontraron los límites de "
                            "mp_bluetooth_init()."
                        )

                    init_block = nimble_text[init_start:deinit_start]

                    early_call = "    nimble_reset_gatts_bss();\\n"
                    callback_marker = "ble_hs_cfg.reset_cb = reset_cb;"

                    port_pos = init_block.find("nimble_port_init();")
                    callback_pos = init_block.find(callback_marker)

                    if init_block.count(early_call) == 1:
                        if port_pos < 0 or callback_pos <= port_pos:
                            raise RuntimeError(
                                "nimble_port_init() o callback "
                                "en una posición inesperada."
                            )

                        init_block = init_block.replace(
                            early_call, "", 1
                        )

                        callback_pos = init_block.find(callback_marker)

                        init_block = (
                            init_block[:callback_pos]
                            + "    nimble_reset_gatts_bss();\\n\\n"
                            + init_block[callback_pos:]
                        )

                        nimble_text = (
                            nimble_text[:init_start]
                            + init_block
                            + nimble_text[deinit_start:]
                        )

                        print(
                            "[prepare-micropython] "
                            "NimBLE GATT reset moved after init."
                        )

                    elif (
                        init_block.count("nimble_reset_gatts_bss();") == 1
                        and port_pos >= 0
                        and (
                            init_block.find("nimble_reset_gatts_bss();")
                            > port_pos
                        )
                    ):
                        print(
                            "[prepare-micropython] "
                            "NimBLE GATT reset already relocated."
                        )
                    else:
                        raise RuntimeError(
                            "La llamada GATT tiene una disposición "
                            "inesperada; se cancela el parche."
                        )

                    with open(nimble_c, "w", encoding="utf-8") as f:
                        f.write(nimble_text)

                    print(
                        "[prepare-micropython] "
                        "NimBLE compatibility patch applied."
                    )
                else:
                    print(
                        "[prepare-micropython] "
                        "NimBLE declarations already absent."
                    )

'''

if marker not in idf_ext_text:
    if needle not in idf_ext_text:
        raise RuntimeError(
            "No se encontró el punto de inserción en idf_ext.py"
        )

    idf_ext_text = idf_ext_text.replace(
        needle, needle + injected, 1
    )
    idf_ext_path.write_text(idf_ext_text)
    print("Parche de compatibilidad NimBLE instalado.")
else:
    print("Parche de compatibilidad NimBLE ya instalado.")

# ============================================================
# PATCH: EV-MUX EVENTS ONLY WHEN MUX IS ENABLED
# ============================================================

p = root / "platform/ev_control_transport.c"
source = p.read_text()

old = """{
    ev_link_ref_t target;
    const char *session_id = NULL;
    uint32_t vm_epoch = 0;
    uint32_t tx_vm_epoch = 0;
    // Keep the event's session storage alive until submit has copied it.
    ev_session_snapshot_t snapshot;"""

new = """{
    // Never inject EV-MUX events into the legacy raw REPL.
    // Events are allowed again when EV-MUX is explicitly enabled.
    if ((type != NULL) && (strcmp(type, "event") == 0) &&
            !ev_stdio_mux_enabled()) {
        return ESP_ERR_INVALID_STATE;
    }

    ev_link_ref_t target;
    const char *session_id = NULL;
    uint32_t vm_epoch = 0;
    uint32_t tx_vm_epoch = 0;
    // Keep the event's session storage alive until submit has copied it.
    ev_session_snapshot_t snapshot;"""

if new not in source:
    if source.count(old) != 1:
        raise RuntimeError(
            "No se encontró exactamente el bloque esperado "
            "en ev_control_transport.c. No se modificó."
        )

    source = source.replace(old, new, 1)
    p.write_text(source)

print("[OK] EV-MUX events gated by runtime state")


# PATCH_TRACE_ISR_EXIT_TO_SCHEDULER
# Define el hook antes de que FreeRTOS incluya portmacro.h.
from pathlib import Path as _PatchPath
import sys as _PatchSys

_msc_file = _PatchPath(_PatchSys.argv[1]) / "platform/storage_writer_msc.c"

if not _msc_file.is_file():
    raise RuntimeError(
        f"No se encontró el archivo esperado: {_msc_file}"
    )

_msc_source = _msc_file.read_text()
_msc_macro = "#ifndef traceISR_EXIT_TO_SCHEDULER\n#define traceISR_EXIT_TO_SCHEDULER()\n#endif\n"

if "PATCH_TRACE_ISR_EXIT_TO_SCHEDULER" not in _msc_source:
    if "traceISR_EXIT_TO_SCHEDULER" not in _msc_source:
        _msc_file.write_text(
            _msc_macro + "\n/* PATCH_TRACE_ISR_EXIT_TO_SCHEDULER */\n" + _msc_source
        )
        print("[OK] Parche aplicado a storage_writer_msc.c")
    else:
        print("[INFO] El hook ya está definido en storage_writer_msc.c")
else:
    print("[INFO] storage_writer_msc.c ya tiene el parche")

# PATCH_FREERTOS_ISR_TRACE_MICROPYTHON_PORT
# Patch the generated MicroPython port during preparation.

_idf_ext_path = root / "idf_ext.py"

if not _idf_ext_path.is_file():
    raise RuntimeError(f"No se encontró {_idf_ext_path}")

_idf_source = _idf_ext_path.read_text()

_idf_anchor = """        merge_board_component_manifest(dst, board)

        return os.path.relpath(src, root)"""

_idf_insert = r"""        merge_board_component_manifest(dst, board)

        # PATCH_FREERTOS_ISR_TRACE_MICROPYTHON_PORT
        mpconfigport_path = os.path.join(mp_port_dir(), "mpconfigport.h")

        with open(mpconfigport_path, encoding="utf-8") as file:
            mpconfigport_source = file.read()

        trace_marker = "/* PATCH_FREERTOS_ISR_EXIT_TO_SCHEDULER */"
        trace_macro = (
            "#ifndef traceISR_EXIT_TO_SCHEDULER\n"
            "#define traceISR_EXIT_TO_SCHEDULER()\n"
            "#endif\n"
        )

        if trace_marker not in mpconfigport_source:
            freertos_include = '#include "freertos/FreeRTOS.h"'

            if mpconfigport_source.count(freertos_include) != 1:
                raise FatalError(
                    "Expected exactly one FreeRTOS.h include in mpconfigport.h"
                )

            mpconfigport_source = mpconfigport_source.replace(
                freertos_include,
                trace_marker + "\n" + trace_macro + "\n" + freertos_include,
                1,
            )

            with open(mpconfigport_path, "w", encoding="utf-8") as file:
                file.write(mpconfigport_source)

            print("[prepare-micropython] FreeRTOS trace hook applied")
        else:
            print("[prepare-micropython] FreeRTOS trace hook already patched")

        return os.path.relpath(src, root)"""

_idf_patch_marker = "# PATCH_FREERTOS_ISR_TRACE_MICROPYTHON_PORT"
_anchor_count = _idf_source.count(_idf_anchor)
_marker_count = _idf_source.count(_idf_patch_marker)

if _anchor_count == 1 and _marker_count == 0:
    _idf_source = _idf_source.replace(_idf_anchor, _idf_insert, 1)
    _idf_ext_path.write_text(_idf_source)
    print("[OK] idf_ext.py preparado para parchear mpconfigport.h")
elif _anchor_count == 0 and _marker_count == 1:
    print("[INFO] idf_ext.py ya tiene el parche FreeRTOS")
else:
    raise RuntimeError(
        f"Estado inesperado en idf_ext.py: "
        f"anchor={_anchor_count}, marker={_marker_count}"
    )

# PATCH_USB_HID_HELPER
_usb_mp_lib = root / "lib/micropython/lib/micropython-lib/micropython/usb"
_usb_helper = repo_root / "tools/usb_hid_patch.py"
_usb_tools = root / "tools"

if not _usb_helper.is_file():
    raise RuntimeError(f"No se encontró el helper: {_usb_helper}")

_usb_tools.mkdir(parents=True, exist_ok=True)
copy2(_usb_helper, _usb_tools / "usb_hid_patch.py")
patch_usb_tree(_usb_mp_lib)
print("[OK] USB HID: helper aplicado al upstream.")

# PATCH_USB_HID_HELPER_IDF_EXPORT_FIX
_idf_usb = _idf_ext_path.read_text(encoding="utf-8")
_old = "        # PATCH_USB_HID_RECONNECT_SAFE_IN_PREPARED_TREE"
_new = "        # PATCH_USB_HID_HELPER_IN_PREPARED_TREE"
_anchor = "        return os.path.relpath(src, root)"

if _idf_usb.count(_anchor) != 1:
    raise RuntimeError("Ancla de prepare_micropython_tree no única")

_injected = r"""        # PATCH_USB_HID_HELPER_IN_PREPARED_TREE
        import sys as _usb_sys
        _usb_tools = os.path.join(root, "tools")
        if _usb_tools not in _usb_sys.path:
            _usb_sys.path.insert(0, _usb_tools)
        from usb_hid_patch import patch_usb_tree
        usb_root = os.path.join(
            mp_build_dir(), "lib", "micropython-lib", "micropython", "usb"
        )
        try:
            patch_usb_tree(usb_root)
        except Exception as exc:
            raise FatalError(
                "USB HID patch failed in prepared MicroPython tree: " + str(exc)
            ) from exc
        print("[prepare-micropython] USB HID helper patches verified.")
"""

if _new in _idf_usb:
    if _idf_usb.count(_new) != 1:
        raise RuntimeError("Marcador nuevo duplicado en idf_ext.py")
elif _old in _idf_usb:
    if _idf_usb.count(_old) != 1:
        raise RuntimeError("Marcador antiguo duplicado en idf_ext.py")
    pos = _idf_usb.index(_old)
    end = _idf_usb.index(_anchor)
    if pos >= end:
        raise RuntimeError("Bloque USB antiguo fuera de posición")
    _idf_usb = _idf_usb[:pos] + _injected + _idf_usb[end:]
    _idf_ext_path.write_text(_idf_usb, encoding="utf-8")
else:
    _idf_usb = _idf_usb.replace(_anchor, _injected + _anchor, 1)
    _idf_ext_path.write_text(_idf_usb, encoding="utf-8")

print("[OK] USB HID: integración de idf_ext.py verificada.")

# PATCH_USB_ROLE_SWITCH_INTEGRATION
_usb_role_helper_source = repo_root / "tools/usb_role_patch.py"
_usb_role_c_source = repo_root / "modules/py_usb_role.c"
_usb_role_tools = root / "tools"
_usb_role_tools.mkdir(parents=True, exist_ok=True)
if not _usb_role_helper_source.is_file() or not _usb_role_c_source.is_file():
    raise RuntimeError("Faltan tools/usb_role_patch.py o modules/py_usb_role.c")
copy2(_usb_role_helper_source, _usb_role_tools / "usb_role_patch.py")
copy2(_usb_role_c_source, _usb_role_tools / "py_usb_role.c")
_usb_hid_module_source = repo_root / "modules/usb_hid.py"
if not _usb_hid_module_source.is_file():
    raise RuntimeError("Falta modules/usb_hid.py en el repositorio")
copy2(_usb_hid_module_source, _usb_role_tools / "usb_hid.py")


_idf_role_source = _idf_ext_path.read_text(encoding="utf-8")
_idf_role_marker = "# PATCH_USB_ROLE_SWITCH_PREPARED_TREE"
_idf_role_anchor = "        return os.path.relpath(src, root)"
if _idf_role_marker not in _idf_role_source:
    if _idf_role_source.count(_idf_role_anchor) != 1:
        raise RuntimeError("USB role patch: ancla prepare_micropython_tree no única")
    _idf_role_insert = r"""        # PATCH_USB_ROLE_SWITCH_PREPARED_TREE
        import sys as _usb_role_sys
        _usb_role_tools = os.path.join(root, "tools")
        if _usb_role_tools not in _usb_role_sys.path:
            _usb_role_sys.path.insert(0, _usb_role_tools)
        from usb_role_patch import patch_micropython_tree
        try:
            patch_micropython_tree(mp_build_dir())
        except Exception as exc:
            raise FatalError("USB role switch patch failed: " + str(exc)) from exc

        # PATCH_USB_HID_CONVENIENCE_MODULE
        _usb_hid_src = os.path.join(root, "tools", "usb_hid.py")
        _usb_hid_dst_dir = os.path.join(mp_port_dir(), "modules")
        if not os.path.isfile(_usb_hid_src):
            raise FatalError("USB HID helper is missing: " + _usb_hid_src)
        os.makedirs(_usb_hid_dst_dir, exist_ok=True)
        shutil.copy2(_usb_hid_src, os.path.join(_usb_hid_dst_dir, "usb_hid.py"))
        print("[prepare-micropython] USB HID convenience module frozen.")
"""
    _idf_role_source = _idf_role_source.replace(
        _idf_role_anchor, _idf_role_insert + _idf_role_anchor, 1
    )
    _idf_ext_path.write_text(_idf_role_source, encoding="utf-8")
elif _idf_role_source.count(_idf_role_marker) != 1:
    raise RuntimeError("USB role patch: marcador duplicado en idf_ext.py")
print("[OK] USB Device/Host role-switch helper integrado en idf_ext.py.")

