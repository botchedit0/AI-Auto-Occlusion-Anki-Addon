"""OS-backed credential records for macOS and Linux."""
import ctypes as C
import shutil
import subprocess
import sys
from contextlib import contextmanager

SERVICE = "Anki Smart Occlusion"


def macos_item(host, data=None):
    cf = C.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    security = C.CDLL("/System/Library/Frameworks/Security.framework/Security")
    ref = C.c_void_p

    def bind(library, name, result, *arguments):
        function = getattr(library, name)
        function.restype = result
        function.argtypes = arguments
        return function

    release = bind(cf, "CFRelease", None, ref)
    create_string = bind(cf, "CFStringCreateWithCString", ref, ref, C.c_char_p, C.c_uint32)
    create_dict = bind(cf, "CFDictionaryCreateMutable", ref, ref, C.c_long, ref, ref)
    set_value = bind(cf, "CFDictionarySetValue", None, ref, ref, ref)
    create_data = bind(cf, "CFDataCreate", ref, ref, C.c_char_p, C.c_long)
    get_length = bind(cf, "CFDataGetLength", C.c_long, ref)
    get_bytes = bind(cf, "CFDataGetBytePtr", ref, ref)
    lookup = bind(security, "SecItemCopyMatching", C.c_int32, ref, C.POINTER(ref))
    add = bind(security, "SecItemAdd", C.c_int32, ref, C.POINTER(ref))
    update = bind(security, "SecItemUpdate", C.c_int32, ref, ref)

    def constant(name):
        return ref.in_dll(security, name)

    @contextmanager
    def references():
        objects = []

        def retain(obj):
            if not obj:
                raise ValueError("Could not prepare the macOS Keychain request.")
            objects.append(obj)
            return obj

        try:
            yield retain
        finally:
            for obj in reversed(objects):
                release(obj)

    def dictionary(retain):
        keys = C.addressof(C.c_byte.in_dll(cf, "kCFTypeDictionaryKeyCallBacks"))
        values = C.addressof(C.c_byte.in_dll(cf, "kCFTypeDictionaryValueCallBacks"))
        return retain(create_dict(None, 0, keys, values))

    with references() as retain:
        query = dictionary(retain)
        for key, value in (
            ("kSecClass", constant("kSecClassGenericPassword")),
            ("kSecAttrService", retain(create_string(None, SERVICE.encode(), 0x08000100))),
            ("kSecAttrAccount", retain(create_string(None, host.encode(), 0x08000100))),
        ):
            set_value(query, constant(key), value)
        if data is None:
            set_value(query, constant("kSecReturnData"), ref.in_dll(cf, "kCFBooleanTrue"))
            value = ref()
            status = lookup(query, C.byref(value))
            if status == 0:
                result = retain(value)
                return C.string_at(get_bytes(result), get_length(result))
        else:
            attributes = dictionary(retain)
            secret = retain(create_data(None, data, len(data)))
            set_value(attributes, constant("kSecValueData"), secret)
            status = update(query, attributes)
            if status == -25300:  # errSecItemNotFound
                set_value(query, constant("kSecValueData"), secret)
                status = add(query, None)
            if status == 0:
                return None
        raise ValueError(f"macOS Keychain could not {'read' if data is None else 'save'} "
                         f"the Smart Occlusion credentials (status {status}).")


def linux_item(host, data=None):
    helper = shutil.which("secret-tool")
    if not helper:
        raise ValueError("ChatGPT sign-in on Linux needs Secret Service and the secret-tool command.")
    operation = ["lookup"] if data is None else ["store", "--label=" + SERVICE]
    try:
        result = subprocess.run([helper, *operation, "service", SERVICE, "installation", host],
                                input=data or b"", capture_output=True, timeout=45)
    except (OSError, subprocess.TimeoutExpired):
        raise ValueError("Could not reach the Linux credential store.") from None
    if result.returncode or (data is None and not result.stdout):
        raise ValueError("Could not access Smart Occlusion credentials. Unlock your Linux keyring and try again.")
    return result.stdout.rstrip(b"\n") if data is None else None


def credential_item(host, data=None):
    if sys.platform == "darwin":
        try:
            return macos_item(host, data)
        except OSError:
            raise ValueError("Could not load macOS Keychain services.") from None
    if sys.platform.startswith("linux"):
        return linux_item(host, data)
    raise ValueError("ChatGPT sign-in requires a supported OS credential store.")
