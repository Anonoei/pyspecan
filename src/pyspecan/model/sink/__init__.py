"""Sinks: the sample sources a `Model` reads from, one block per `next(count)`

`Sink` is the base: sample rate and center frequency (floats in Hz, read and printed with `pysdrlib.units`), the last block (`samples`,
read only, complex64), whether it
follows the one before (`contiguous`), its place (`block_index`, `block_time`), and what views show about the source
(`status`, `live_status`, `stream_status`). `SinkFile` reads files (pysdrlib `File`), `SinkLive` radios (pysdrlib
`Device`, local or on a server; `SinkLive` is the class in `live` and its mixins `live_open`, `live_capture`, `live_status`
and `live_group`), `SinkTcpIq` TCP IQ streams (pysdrlib `tcpiq`). Each module's `args_*` adds that
sink's command line options (`options`: the options that name a radio, `-d`, `--remote`, `--serial`, `--label`,
`--init`, `--arg`). A subclass sets what the source reports with `adopt(fs, cf)` and `deliver(samples)`, never the
fields.
"""
from .file import SinkFile, args_file
from .live import SinkLive, args_live
from .sink import Sink
from .tcpiq import SinkTcpIq, args_tcpiq
