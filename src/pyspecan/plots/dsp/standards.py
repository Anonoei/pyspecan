"""Wireless standards as Decode presets: the rpps profile, and the channel plan that turns a channel number into a frequency

Pure data and arithmetic, no rpps: the Decode plot picks one by name (its `standard` setting), with an optional channel
number, and the profile and the frequency follow. A standard without a channel plan (cellular: the cell is wherever the
analyzer is tuned) decodes the center frequency, or the Decode plot's own `channel`.
"""
from dataclasses import dataclass
from typing import Callable


@dataclass(frozen=True)
class Standard:
    profile: str                                     # the rpps profile
    plan: Callable[[int], float] | None = None       # channel number -> Hz, None: the tuned frequency
    channels: tuple[int, int] = (0, 0)               # the numbers the plan has, first to last
    default: int = 0                                 # the channel taken when none is given
    about: str = ""

def _wifi24(n: int) -> float:
    return 2484e6 if n == 14 else (2407 + 5 * n) * 1e6

def _wifi5(n: int) -> float:
    return (5000 + 5 * n) * 1e6

def _zigbee(n: int) -> float:
    return (2405 + 5 * (n - 11)) * 1e6

def _dect(n: int) -> float: # the European carriers 0 to 9
    return 1897.344e6 - n * 1.728e6

def _btbr(n: int) -> float: # 79 channels of 1 MHz
    return (2402 + n) * 1e6

def _ble(n: int) -> float:
    return {37: 2402e6, 38: 2426e6, 39: 2480e6}[n]

STANDARDS: dict[str, Standard] = {
    "BLE advertising": Standard("ble/adv", _ble, (37, 39), 37, "Bluetooth Low Energy advertising channels 37, 38, 39 at 1 Mb/s (needs 4 MS/s)"),
    "BLE 2M advertising": Standard("ble/adv_2m", _ble, (37, 39), 37, "the same at 2 Mb/s (needs 8 MS/s)"),
    "Wi-Fi 2.4 GHz 11n": Standard("ieee80211n/ht_mixed", _wifi24, (1, 14), 6, "802.11n 20 MHz channels 1-14 (needs 20 MS/s)"),
    "Wi-Fi 2.4 GHz 11b": Standard("ieee80211b/long", _wifi24, (1, 14), 6, "802.11b DSSS channels 1-14 (needs 44 MS/s)"),
    "Wi-Fi 5 GHz 11a": Standard("ieee80211a/ofdm", _wifi5, (36, 165), 36, "802.11a OFDM, 5 GHz channel numbers (needs 20 MS/s)"),
    "Wi-Fi 5 GHz 11n": Standard("ieee80211n/ht_mixed", _wifi5, (36, 165), 36, "802.11n 20 MHz, 5 GHz channel numbers (needs 20 MS/s)"),
    "ZigBee 802.15.4": Standard("ieee802154/2450", _zigbee, (11, 26), 11, "802.15.4 in the 2.4 GHz band, channels 11-26 (needs 4 MS/s)"),
    "Wi-Fi 5 GHz 11ac": Standard("ieee80211ac/vht_sig", _wifi5, (36, 165), 36, "802.11ac headers (VHT-SIG), 5 GHz channel numbers (needs 20 MS/s)"),
    "Wi-Fi 2.4 GHz 11ax": Standard("ieee80211ax/he_sig", _wifi24, (1, 14), 6, "802.11ax headers (HE-SIG), channels 1-14 (needs 20 MS/s)"),
    "Wi-Fi 5 GHz 11ax": Standard("ieee80211ax/he_sig", _wifi5, (36, 165), 36, "802.11ax headers (HE-SIG), 5 GHz channel numbers (needs 20 MS/s)"),
    "Wi-Fi 5 GHz 11be": Standard("ieee80211be/u_sig", _wifi5, (36, 165), 36, "802.11be headers (U-SIG), 5 GHz channel numbers (needs 20 MS/s)"),
    "BLE coded advertising": Standard("ble/coded", _ble, (37, 39), 37, "Bluetooth LE Coded PHY on advertising channels 37, 38, 39 (needs 4 MS/s)"),
    "Bluetooth BR ACL": Standard("btbr/acl", _btbr, (0, 78), 0, "Bluetooth BR 1 Mb/s ACL packets, channels 0-78 at 2402 + n MHz (needs 4 MS/s)"),
    "Bluetooth EDR": Standard("btbr/edr", _btbr, (0, 78), 0, "Bluetooth EDR payloads (pi/4-DQPSK, 8DPSK), channels 0-78 (needs 4 MS/s)"),
    "DECT": Standard("dect/rfp", _dect, (0, 9), 0, "DECT fixed part, European carriers 0-9 at 1897.344 - n x 1.728 MHz (needs 4.608 MS/s)"),
    "802.15.4g Wi-SUN FSK": Standard("ieee802154g/fsk", about="802.15.4g MR-FSK at the tuned frequency (needs 400 kS/s)"),
    "802.15.4g Wi-SUN coded": Standard("ieee802154g/fsk_coded", about="802.15.4g MR-FSK with its FEC at the tuned frequency (needs 400 kS/s)"),
    "Z-Wave R1": Standard("zwave/r1", about="Z-Wave 9.6 kb/s at the tuned frequency, 868.42 MHz in Europe (needs 153.6 kS/s)"),
    "Z-Wave R2": Standard("zwave/r2", about="Z-Wave 40 kb/s at the tuned frequency, 908.42 MHz in the US (needs 153.6 kS/s)"),
    "Z-Wave R3": Standard("zwave/r3", about="Z-Wave 100 kb/s at the tuned frequency (needs 153.6 kS/s)"),
    "LoRa": Standard("lora/explicit", about="a LoRa frame with an explicit header at the tuned frequency (needs 125 kS/s)"),
    "Sigfox uplink": Standard("sigfox/uplink", about="a Sigfox uplink at the tuned frequency (needs 800 S/s)"),
    "GPS L1 C/A": Standard("gps/l1ca", about="GPS L1 C/A navigation of one satellite, tuned to 1575.42 MHz (needs 2.046 MS/s)"),
    "GPS L1C": Standard("gps/l1c", about="GPS L1C navigation of one satellite, tuned to 1575.42 MHz (needs 4.092 MS/s)"),
    "GPS L2C": Standard("gps/l2c", about="GPS L2C navigation of one satellite, tuned to 1227.6 MHz (needs 2.046 MS/s)"),
    "GPS L5": Standard("gps/l5", about="GPS L5 navigation of one satellite, tuned to 1176.45 MHz (needs 20.46 MS/s)"),
    "TETRA downlink": Standard("tetra/downlink_sync", about="a TETRA downlink synchronization burst at the tuned frequency (needs 144 kS/s)"),
    "UMTS downlink": Standard("umts/pccpch", about="a UMTS (WCDMA) cell's primary CCPCH at the tuned frequency (needs 15.36 MS/s)"),
    "cdma2000 forward": Standard("cdma2000/sync", about="a cdma2000 carrier's Sync Channel at the tuned frequency (needs 4.9152 MS/s)"),
    "GSM downlink": Standard("gsm/downlink", about="a GSM downlink at the tuned frequency (needs 1.08 MS/s)"),
    "LTE downlink": Standard("lte/downlink", about="an LTE cell at the tuned frequency, to its MIB and SIB1 (needs 15.36 MS/s)"),
    "NR downlink": Standard("nr/downlink", about="a 5G NR cell at the tuned frequency, to its MIB and SIB1 (needs 7.68 MS/s)"),
}
NAMES = tuple(STANDARDS)

def standard(name: str) -> Standard:
    if name not in STANDARDS:
        raise ValueError(f"unknown standard {name!r}, one of: {', '.join(STANDARDS)}")
    return STANDARDS[name]

def frequency(name: str, channel: int = 0) -> float | None:
    """The center frequency of `channel` of standard `name` [Hz] (the standard's default for 0), None for a standard
    without a channel plan; ValueError for a channel it does not have"""
    std = standard(name)
    if std.plan is None:
        return None
    n = channel or std.default
    lo, hi = std.channels
    if not lo <= n <= hi:
        raise ValueError(f"{name} has channels {lo} to {hi}, not {n}")
    if name.startswith("Wi-Fi 5") and not (n % 4 == 0 and n <= 144 or n >= 149 and (n - 149) % 4 == 0):
        raise ValueError(f"{name} has no channel {n}: the 5 GHz channels are 36, 40, ... 144 and 149, 153, ... 165")
    if name.startswith("BLE") and n not in (37, 38, 39):
        raise ValueError("BLE advertises on channels 37, 38 and 39")
    return std.plan(n)
