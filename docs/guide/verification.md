# Verification

pyspecan is not a calibrated receiver, and nothing here makes it one. What `pyspecan.verify` does is run the checks a
laboratory would, with the uncertainty of the reference in the decision, and keep the evidence as a report.

- **Self-checks** (`python -m pyspecan selftest`): pyspecan's own math (the CISPR filter's shape, the quasi-peak and
  average detectors, the frequency counter, the power meter, the lock-in) against what is true by construction. No radio.
- **Checks on readings** (`python -m pyspecan evaluate readings.json`): level accuracy and linearity, frequency
  accuracy, filter bandwidth, flatness, noise floor, detector pulse response, any limit. You apply a known stimulus, write
  down what the receiver read, and the check judges it. The **limits are arguments**: take them from the standard or
  specification, in the edition you verify against. None are built in, so nothing claims a number the standard does not.
- **Report**: json, text or one html page, with the setup you state (instrument, serial, operator, reference equipment and
  its certificates, temperature) and a SHA-256 digest. `python -m pyspecan check report.json` says whether the
  report was changed after it was made.

A result **passes** when the reading plus or minus two standard uncertainties is inside its limits, **fails** when it is wholly
outside, and is **inconclusive** when a limit lies within that interval: a source or a reading too uncertain to decide
does not give a pass. The report as a whole is the worst of its results.

!!! warning "What this is not"
    A report is a self-verification record. It is not an accreditation or a certificate, and it does not state compliance
    with CISPR 16-1-1 or any standard. That takes an accredited laboratory, traceable calibrations, and for an EMC receiver
    hardware that meets the standard (preselection, overload margin, the pulse response) which software cannot add. The
    EMI Scan's quasi-peak and filters are approximations (see [Plots](plots.md#detectors-and-cispr-weighting)); the
    `pulse_response` check is how you compare a receiver's detector with the standard's own table, which you supply.

## The radio's own state

`selftest` and `evaluate` take `--radio NAME` (and `--serial`): the radio is opened for the check and asked what it knows of itself.
The report's meta gets its clock source, temperature and calibration (when it has them), and the results are whether its reference
and LO synthesizers are locked, how old its level calibration is (`--max-age-days`, 365 by default) and how far the chip has warmed
since it was made. What a radio does not report is left out, never invented, and none of it replaces a calibration against a
reference you trust.

## The quasi-peak detector against CISPR 16-1-1

`python -m pyspecan selftest --pulse-response` runs the EMI Scan's quasi-peak weighting on pulse trains at the rates of
the standard's pulse response table (the level that gives the same reading, relative to the band's reference rate: 25 Hz for
band A, 100 Hz for B and C/D) and judges the difference against its tolerance. The reference values are a transcription from a
secondary source and unverified (the standard's own table is not freely available): check them against Table 2 of your edition, and
pass the table you hold to `checks.pulse_response` for a verification that matters. What it finds, with a frame as wide as a
pulse through the band's filter (1 / RBW):

- Band A is inside the tolerance at every rate of the table (1 Hz to 100 Hz).
- Band B is 1 to 4 dB off the table between 2 and 20 Hz (outside tolerance by up to 2 dB; 1 Hz passes, 1000 Hz misses by
  0.1 dB), and C/D about 2 dB off at 10 and 20 Hz (outside by up to 1.1 dB), in the same direction: the weighting reads slow pulse trains lower, relative to fast ones, than the standard's receiver does. A quasi-peak of a slowly
  repeating disturbance here can read lower than a compliant receiver's, which is not the safe direction for screening.
- The weighting steps once a frame, so a frame much wider than a pulse reads differently again (the result names the frame
  it used): the EMI Scan's frames are the FFT's, and wider than that.

The detector's definition is published (Krug, Braun and Russer, *Advances in Radio Science* 2, 2004): charge and discharge
through first-order time constants, a critically damped meter of two identical first-order stages, the maximum of the meter's
output as the reading, fed the receiver's IF envelope. Run from that definition, with a Gaussian IF envelope for each pulse and
an event-driven simulation, the response matches the transcribed table at the fast rates and is within about 1 to 3 dB at 10 and
20 Hz in bands B and C/D; no single choice of the meter's time constant or the pulse width brings every band inside the
tolerance. What is left is either in the transcription or in details of the standard's circuit that are only in the standard,
so the way to settle it is to compare against the table you hold: `python -m pyspecan selftest --reference table.json`,
with `{"B": {"ref_prf": 100, "points": [[1000, -4.5, 1.0], ...]}, ...}` from Table 2 of your edition (`references.load`).

That is the "approximation" the EMI Scan has said it is, with numbers. A receiver you verify with the same check (a pulse
generator at each rate, the readings in a readings file) is judged the same way.

## A real-time claim

`checks.poi_claim` decides whether an analyzer may say it sees every burst of a given length (its probability of intercept is
1). It is three results: the **analysis** (`measure.poi.min_duration`: the shortest burst read within a level accuracy wherever
it falls against the frames, from the FFT size, overlap and window: a Blackman window at 75 % overlap and 1024 points at 1 MHz
is 667 us for 1 dB), the **speed** (a frame computed before the next arrives) and the **gaps** (no samples lost). The
last is inconclusive unless the source can see every loss it has (pysdrlib's `loss_detection`, when it has the field), since a
loss that goes unseen would void the claim: *nothing lost that it could see* is not *nothing lost*. Without the frame time or the
count of lost samples, those results say they were not measured.

## Network measurements (needs a transmitter)

`pyspecan.measure.network` has the calculations of a network analyzer, on samples: a `chirp` stimulus, the `delay` of a
received signal to a fraction of a sample (so a link's transmit to receive latency is measured, not assumed), the `transfer`
function with its coherence, a one-port `calibrate` from a short, an open and a load, and `time_domain` with `reflections`: the
distance to each reflection, which is what a time domain reflectometer shows. They are tested against simulated cables and
filters. The [Network plot](plots.md#network) does this on a radio's own transmitter and receiver, with `--allow-tx`. It is
untried on hardware.

## From Python

```python
--8<-- "examples/verify.py"
```

A readings file is `{"meta": {...}, "checks": [{"check": "level_accuracy", "args": {...}}, ...]}`, each `args` the keyword
arguments of a function in `pyspecan.verify.CHECKS`. The exit status is 0 for a pass and 1 otherwise (2 for an error).
