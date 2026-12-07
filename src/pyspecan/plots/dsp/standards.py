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
