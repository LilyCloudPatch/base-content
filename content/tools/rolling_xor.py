"""Apply the bytewise rolling XOR used by reviewed MSG and ECL payloads."""


def xor_rolling(data, key=0x77, step=7, increment=16):
    result = bytearray(data)
    for index, byte in enumerate(data):
        result[index] = byte ^ key
        key = (key + step) & 255
        step = (step + increment) & 255
    return bytes(result)
