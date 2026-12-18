"""pyspecan's settings: the tuning numbers, one class a module: how much is kept, looked at or waited for.

Read them where they are used (`settings.<module>.NAME`), never imported by name, so that a change made while running is followed.
Protocol and format constants stay beside their code (tests/unit/policy/test_settings.py lists them).
"""

class web_websocket: # controller.WEB.websocket
    MAX_IN_FLIGHT = 2 # frames sent to a client that it has not acknowledged yet
    STALL = 2.0 # [s] without an ack and the client is treated as not acknowledging at all

class zoom: # plots.zoom
    MARGIN = 0.15 # of the window's width drawn in detail on each side of it: a small pan needs no new frame
    OUTSIDE = 4   # the rest of the span gets points / this
    BINS = 512    # a window with fewer FFT bins than this is transformed again, finer
    MAX_NFFT = 1 << 20   # the finest FFT a zoom makes
    MAX_SECONDS = 0.5    # and the longest frame of samples it waits for
    FRAMES = 4    # frames of it a PSD averages, Persistence draws PST_FRAMES
    PST_FRAMES = 32
    ROW_BINS = 2048 # columns of a zoomed spectrogram at most
    RING_BYTES = 64 << 20 # a radio's newest samples kept for zooming, at most

class web_wire: # controller.WEB.wire
    DELTA_MAX = 0.5 # a d2 is sent while fewer than this share of the values changed, else the q2 is smaller
    LEVEL = 6 # zlib level of a small message
    LARGE = 256 * 1024 # [bytes] a message this big (a persistence image) is deflated at LARGE_LEVEL
    LARGE_LEVEL = 1 # 6 times faster than 6 on such an image, for about a third more bytes

class console: # controller.console
    WINDOW = 2.0 # [s] the frame rate is averaged over

class keeper: # controller.keeper
    MAX_HELD = 64 * 1024 * 1024 # samples held in memory (512 MB of complex64)

class presets: # controller.presets
    REGISTERS = 10 # numbered registers, 1 to 10 (SCPI's *SAV and *RCL)

class scpi: # controller.scpi
    MAX_LINE = 1 << 16

class tkgui_axes: # controller.tkGUI.axes
    MARK_TOP_PX = 22 # a point marker's triangle stays this far below the top, so its label shows
    NARROW_PX = 220 # a narrower image keeps its tick labels and gives up its y title and level scale

class tkgui_base: # controller.tkGUI.base
    POLL = 20 # [ms] between checks for new frames

class tkgui_panels: # controller.tkGUI.panels
    BAR = 10 # [px] thickness of the drop indicator

class measure_flatness: # measure.flatness
    MAX_DB = 20.0 # the most a correction lifts a bin
    CENTER = 0.5 # the middle share of the band that is 0 dB

class measure_peaks: # measure.peaks
    FLOOR_SAMPLE = 16384 # the most levels a median is taken over

class measure_settling: # measure.settling
    HEAD = 0.1 # the share of the record the first value is read over
    TAIL = 0.1 # and the final one

class measure_zerospan: # measure.zerospan
    SIGMAS = 4.0 # the filter reaches this many time-domain standard deviations each side

class model_sink_radios: # model.sink.radios
    PROBE_TIMEOUT = 2.0 # [s] a known server has to answer in when looking for a radio, else it is skipped

class bearing: # plots.bearing
    RANGE = 90.0 # degrees either side of broadside
    FLOOR = -30.0 # dB under the peak where the history's colors start

class chanoccupancy: # plots.chanoccupancy
    MAX_CHANNELS = 256

class delay: # plots.delay
    OVERSAMPLE = 8 # points a sample in the correlation: a delay between samples is found at its place
    MAX_SAMPLES = 1 << 14
    PEAK_RATIO = 4.0 # a peak below this many times the rest of the correlation is not a delay

class drag: # plots.drag
    EDGE_PX = 6 # how near (pixels) a band edge or marker has to be to grab it
    MIN_DRAG_PX = 6 # a drag narrower than this draws nothing
    MARK_PX = 12 # how near (pixels, vertically) a point marker's triangle has to be

class dsp_analyzer: # plots.dsp.analyzer
    DETECT_SAMPLES = 4096 # baseband samples the full search looks at (its time grows with them)
    HISTORY = 8192 # baseband samples kept for the plots
    SPAN = 8 # matched filter half length, symbols
    MIN_SAMPLES = 512 # baseband samples needed to look for symbols
    HOLD = 2 # blocks a signal the search missed is still shown
    KEEP_LOCKS = 32 # locks followed at once: the least recently used is let go
    RECHECK_S = 1.0 # seconds between checks that the modulation is still the one found (about half a follow's cost)

class dsp_channel: # plots.dsp.channel
    GRID_ROWS = 96 # the coherence image
    GRID_COLS = 192

class dsp_common: # plots.dsp.common
    PATH_UP = 32 # matched filter points a symbol for the paths between symbols

class dsp_decode: # plots.dsp.decode
    HISTORY = 200 # blocks the message counts are drawn over

class dsp_demod: # plots.dsp.demod
    LIM = 1.5 # half range of an empty constellation

class dsp_identify: # plots.dsp.identify
    SPECTRUM_BINS = 512
    MAX_CAPTURE = 1 << 24 # samples a profile's capture holds at most (128 MB)

class dsp_structure_frames: # plots.dsp.structure.frames
    CONFIRM = 2 # frame searches in a row that must find a period before it is drawn
    DROP = 3 # searches in a row that do not find the period drawn before it is dropped

class dual: # plots.dual
    POINTS = 2000 # points drawn of a longer spectrum

class emi: # plots.emi
    MAX_SAMPLES = 1 << 23 # a dwell is cut to this many samples

class floortrend: # plots.floortrend
    MIN_SPAN = 5.0 # [s] of history before a drift is quoted

class kurtosis: # plots.kurtosis
    SIGMAS = 4.0 # how far over what noise gives a bin must be to be called non-Gaussian

class layout: # plots.layout
    TAB_NAME_MAX = 40

class logic: # plots.logic
    MAX_ROWS = 40

class measure: # plots.measure
    TREND_AXES = 3 # most value axes (one per unit), the rest share the last

class pulse: # plots.pulse
    MAX_ROWS = 40

class pst: # plots.pst
    MAX_WIDTH = 1024 # histogram columns at most, unless Width asks for more

class reduce: # plots.reduce
    COLS = 500 # screen columns: traces longer than 2 * COLS points are drawn as a min / max envelope
    IMAGE_ROWS = 512 # image rows drawn at most (rows beyond are max-pooled)

class report: # plots.report
    MAX_POINTS = 1500

class scope: # plots.scope
    MAX_SPAN = 1 << 22 # most samples one screen holds, bounds the carried history

class spg: # plots.spg
    HIST_LO = -400.0 # [dB] the levels the histogram counts, the ones past held at the ends
    HIST_HI = 400.0
    MAX_ROWS = 4096 # the most rows a spectrogram keeps
    HIST_STEP = 0.5 # dB: the bins of the level histogram a spectrogram keeps of its history

class spurs: # plots.spurs
    LISTED = 12

class sweep: # plots.sweep
    KEEP = 0.8 # of each step's span is used: the edges roll off in the radio's filters
