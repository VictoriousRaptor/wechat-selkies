#!/usr/bin/python3
from fnmatch import fnmatchcase
import hashlib
import os
from pathlib import Path
import stat
import sys
from tempfile import NamedTemporaryFile
from xml.parsers import expat
from xml.etree import ElementTree as ET


# Unmodified Labwc autostart defaults shipped by the Wayland branch.
LEGACY_AUTOSTART = {
    "c60d60031e30077104da942cfea53f211093e84b4f789851c95a6c465bc03d90",
    "8763b3dc1bec3469d69a42bafd8c2cac1c3cfd1d65c84fc1fe8f437f83a2f693",
    "8a1ebabb51920d051a99f7422090dee411fb5adf2de1fcae10a2d93cd758a8e9",
    "20a6e34c61b0da57401b22f608aa967cb6ef8e620ec71d9f00117278e68e52ec",
    "40ea9f953eeec2137589b30140a63c9d25884577cb0de517180ba5f608ecf4dd",
    "122f79c3fcbe9ae6a217940f3bd956b7167d36b5c017c138de35e6bb38f94211",
}


def replace_file(path, content):
    mode = stat.S_IMODE(path.stat().st_mode)
    with NamedTemporaryFile(dir=path.parent, delete=False) as temporary:
        try:
            temporary.write(content)
            temporary.close()
            os.chmod(temporary.name, mode)
            os.replace(temporary.name, path)
        finally:
            Path(temporary.name).unlink(missing_ok=True)


def migrate_autostart(path, defaults):
    if not path.is_symlink() and path.is_file():
        script = path.read_bytes().replace(b"\r\n", b"\n")
        if hashlib.sha256(script).hexdigest() in LEGACY_AUTOSTART:
            replace_file(path, defaults.read_bytes())


def insert_search_rule(config, rule):
    root = ET.fromstring(config)
    namespace = root.tag.rpartition("}")[0]
    prefix = f"{namespace}}}" if namespace else ""
    # Selkies reads the first applications block and uses its first matching rule.
    for element in root.findall(f"{prefix}applications[1]/{prefix}application"):
        attrs = {key: value.casefold() for key, value in element.attrib.items()}
        if attrs.get("type", "utility") != "utility" or not all(
            fnmatchcase("wechat", attrs.get(key, "*")) for key in ("class", "name", "title")
        ):
            continue
        popup_policy = (attrs.get("type") == "utility"
                        and "wechat" in (attrs.get("class"), attrs.get("name")))
        if popup_policy and element.find(f"{prefix}focus") is not None:
            return config
        break

    # Locate the first applications section without serializing the user's XML.
    parser = expat.ParserCreate()
    stack = []
    section = None
    first_child = None
    root_end = None

    def start(name, _attrs):
        nonlocal first_child
        if (len(stack) == 2 and stack[-1].rsplit(":", 1)[-1] == "applications"
                and section is None and first_child is None):
            first_child = parser.CurrentByteIndex
        stack.append(name)

    def end(name):
        nonlocal section, root_end
        offset = parser.CurrentByteIndex
        if len(stack) == 2 and name.rsplit(":", 1)[-1] == "applications" and section is None:
            section = name.encode(), offset
        elif len(stack) == 1:
            root_end = name.encode(), offset
        stack.pop()

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.Parse(config, True)

    if section is None:
        name, offset = root_end
        if config[offset:].startswith(b"</" + name):
            block = b"  <applications>\n    " + rule + b"\n  </applications>\n"
            return config[:offset] + block + config[offset:]
        # Expand a self-closing root, e.g. <labwc_config/>.
        return (config[:offset - 2] + b">\n  <applications>\n    " + rule
                + b"\n  </applications>\n</" + name + b">" + config[offset:])

    name, offset = section
    if first_child is not None:
        return config[:first_child] + rule + b"\n    " + config[first_child:]
    if config[offset:].startswith(b"</" + name):
        return config[:offset] + b"\n    " + rule + b"\n  " + config[offset:]
    return config[:offset - 2] + b">\n    " + rule + b"\n  </" + name + b">" + config[offset:]


def main(defaults, rule):
    config_home = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    labwc = config_home / "labwc"
    try:
        migrate_autostart(labwc / "autostart", defaults)
        # Match Selkies' Wayland config discovery order.
        for path in (labwc / "rc.xml", config_home / "openbox/rc.xml"):
            if not path.is_file():
                continue
            if not path.is_symlink():
                original = path.read_bytes()
                updated = insert_search_rule(original, rule)
                if updated != original:
                    replace_file(path, updated)
            break
    except (OSError, ET.ParseError, expat.ExpatError) as error:
        print(f"wechat-selkies: Could not migrate Wayland configuration: {error}", file=sys.stderr)


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2].encode())
