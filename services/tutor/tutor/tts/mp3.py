"""Length of an MP3 byte string, from its frame headers (no decoder needed)."""

from __future__ import annotations

# kbps by [is MPEG-1][layer index 1..3 = III, II, I][bitrate index]
_BITRATES = {
    (True, 3): (0, 32, 64, 96, 128, 160, 192, 224, 256, 288, 320, 352, 384, 416, 448),
    (True, 2): (0, 32, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 384),
    (True, 1): (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320),
    (False, 3): (0, 32, 48, 56, 64, 80, 96, 112, 128, 144, 160, 176, 192, 224, 256),
    (False, 2): (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160),
    (False, 1): (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160),
}
_RATES = {3: (44100, 48000, 32000), 2: (22050, 24000, 16000), 0: (11025, 12000, 8000)}


def mp3_duration_ms(data: bytes) -> int:
    """Sum of the frame lengths in ms; 0 when no frame is found."""
    i, n, seconds = 0, len(data), 0.0
    if data[:3] == b"ID3" and n > 10:  # skip an ID3v2 tag
        i = 10 + ((data[6] & 0x7F) << 21 | (data[7] & 0x7F) << 14 | (data[8] & 0x7F) << 7 | (data[9] & 0x7F))
    while i + 4 <= n:
        b1, b2 = data[i + 1], data[i + 2]
        version, layer = (b1 >> 3) & 3, (b1 >> 1) & 3
        br_i, sr_i, pad = b2 >> 4, (b2 >> 2) & 3, (b2 >> 1) & 1
        if data[i] != 0xFF or b1 & 0xE0 != 0xE0 or version == 1 or layer == 0 or br_i in (0, 15) or sr_i == 3:
            i += 1
            continue
        mpeg1 = version == 3
        kbps = _BITRATES[(mpeg1, layer)][br_i]
        rate = _RATES[version][sr_i]
        if layer == 3:  # Layer I
            samples, size = 384, (12000 * kbps // rate + pad) * 4
        else:
            samples = 1152 if (layer == 2 or mpeg1) else 576
            size = samples // 8 * 1000 * kbps // rate + pad
        seconds += samples / rate
        i += max(size, 4)
    return round(seconds * 1000)
