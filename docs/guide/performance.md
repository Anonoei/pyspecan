# Performance

`python tools/benchmark.py` times every plot alone on a synthetic capture and gives its cost in PSDs (a PSD on the same
blocks is 1.0), its median / p90 / first block in ms, and its share of real time (over 100% it can not keep up with
live samples at that rate on its own).

```
python tools/benchmark.py                            # every plot, the analyzer's defaults (1 MS/s, 1024 FFT, 50 ms blocks)
python tools/benchmark.py --nfft 4096 --sweep 20     # other FFT size / block length
python tools/benchmark.py --plots psd,scope,scalogram
python tools/benchmark.py --runs 5                   # median of 5 passes (default 3)
python tools/benchmark.py --markers                  # also what each marker kind adds to a PSD
python tools/benchmark.py --set "Scope trig_mode=roll" --set "PSD points=0"
python tools/benchmark.py --update-baseline          # keep this run as this machine's baseline
python tools/benchmark.py --check                    # compare with it; exit 1 on a regression
```

Baselines and saved runs (`--save`) are kept in `.benchmarks/`, out of git: timings are of one machine.

Timings on a shared machine vary by a third from run to run, so a cost is a guide to within that: run the benchmark a few times and
take the median (`--runs`, default 3, does this) before changing a declared one, and leave it alone when it is within about a quarter.

The cost is what pickers show in a plot's tooltip (light under 2 PSDs, heavy from 10). The benchmark marks a plot
whose measured cost is more than twice off the declared one: update its `ABOUT`. A plot that analyses in the
background (Waveform ID, Hopping, Bursts, Frame Raster, Signal Profile) is waited for and its run counted: the view
does not wait for it, but the machine does the work.

## Keeping a layout live

- The spectrum plots transform with `pysdrlib.fft` (plans kept, batches, threads, and a framed transform that reads the frames
  where they lie, with no copy) and make the power of each frame as they transform it. Sizes its own kernel has no plan for are
  numpy's. `pysdrlib.fft.available()` says whether the kernel is in use.
- In a layout plots share the FFT frames (plots asking for the same mode, FFT size and window get the same frames,
  computed once a block) and the DSP plots one signal search and lock, so together they cost less than the sum.
- A heavy plot's "Update every" set to N renders every Nth block and skips the ones between, so the rest of the layout
  keeps up.
- `-st` / `--sweep_time` (the time of samples a tick reads: milliseconds, or with a unit, `0.1s`) and `--show` (ms between frames) set the update rate: lower both for a faster
  scope, raise `-st` to read more of a fast radio per frame. Blocks hold at most `--max_fft` realtime frames and
  `--block_max` samples.
- `--gapless` reads everything a radio delivers instead of the newest block, so a slow layout lags (the backlog is the lag readout) instead of skipping; it needs the layout to keep up on average.
- A live radio's recording keeps every sample even when the display skips blocks.
