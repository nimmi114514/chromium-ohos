#!/usr/bin/env python3
"""Check the isolated Data Decoder smoke fixture without launching a browser."""

from pathlib import Path
import re
import struct
import subprocess
import tempfile
import xml.etree.ElementTree as ET
import zlib


def check_payloads(code):
    xml = re.search(r'xml_->Parse\("([^"]+)"', code)[1]
    assert ET.fromstring(xml).tag == 'probe'
    numbers = code.split('kGreenPng[] = {', 1)[1].split('};', 1)[0]
    png = bytes(int(x, 16) for x in re.findall(r'0x[0-9a-f]{2}', numbers))
    assert png[:8] == b'\x89PNG\r\n\x1a\n'
    pos = 8
    for chunk in (b'IHDR', b'IDAT', b'IEND'):
        size, tag = struct.unpack_from('!I4s', png, pos)
        assert tag == chunk
        data = png[pos + 8:pos + 8 + size]
        crc, = struct.unpack_from('!I', png, pos + 8 + size)
        assert zlib.crc32(tag + data) == crc
        if tag == b'IHDR':
            assert struct.unpack('!IIBBBBB', data) == (1, 1, 8, 6, 0, 0, 0)
        elif tag == b'IDAT':
            # Filter 0, opaque green RGBA.
            assert zlib.decompress(data) == bytes([0, 0, 255, 0, 255])
        else:
            assert size == 0
        pos += size + 12
    assert pos == len(png)


def main():
    fork = Path(__file__).resolve().parents[1]
    source = fork.parents[1] / 'src'
    patch = fork / 'diagnostics/decoder-smoke.patch'
    target = Path('content/browser/browser_main_loop.cc')
    assert re.findall(r'^\+\+\+ b/(.+)$', patch.read_text(), re.M) == [str(target)]
    with tempfile.TemporaryDirectory() as directory:
        output = Path(directory) / target
        output.parent.mkdir(parents=True)
        output.write_bytes((source / target).read_bytes())
        subprocess.run(['patch', '-s', '-p1', '--batch', '--fuzz=0', '-i', str(patch)],
                       cwd=directory, check=True)
        source_text = output.read_text()
    smoke = source_text.split('class PhoneDecoderSmoke final', 1)[1]
    smoke = smoke.split('void BindHidManager(', 1)[0]
    check_payloads(smoke)
    assert 'command->HasSwitch("ohos-phone-decoder-smoke")' in smoke
    assert 'command->HasSwitch("ohos-phone-ui")' in smoke
    assert '!command->HasSwitch(switches::kSingleProcess)' in smoke
    assert '::ohos::phone_fork::IsPhoneForkBrowser()' in smoke
    assert '::ohos::phone_fork::IsPhoneForkServerConnected()' in smoke
    assert 'options.WithObserver(weak_.GetWeakPtr())' in smoke
    assert smoke.count('.QueryVersion(') == 2
    assert smoke.count('.set_disconnect_handler(') == 2
    assert 'base::Seconds(8)' in smoke and 'weak_.InvalidateWeakPtrs()' in smoke
    for call in ('WithSandbox', 'WithExtraCommandLineSwitches', 'FlushForTesting',
                 'AddObserver(', 'base::RunLoop'):
        assert call not in smoke, call


if __name__ == '__main__':
    main()
