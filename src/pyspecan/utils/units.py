"""pyspecan's own quantities, built on `pysdrlib.units` (`Quantity.extend`): a time in milliseconds

`parse_ms("50")` is 50, `parse_ms("0.5s")` 500, `parse_ms("2m")` 120000 (`-st`, the time of samples read per tick)
"""
from pysdrlib import units

parse_ms = units.parse_time.extend(
    expected="a time in milliseconds such as 50, 0.5s or 2m",
    suffixes={"s": 1000, "ms": 1, "us": "0.001", "µs": "0.001", "μs": "0.001", "ns": "0.000001",
              "m": 60000, "min": 60000, "h": 3600000})
