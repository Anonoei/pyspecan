# When to use pyspecan

pyspecan gives you much of the workflow of a bench spectrum analyzer on a radio you choose. It does not give you a bench
analyzer's guaranteed measurement performance, which comes from that instrument's hardware and calibration.

## What you get

- **Free and open source** (GPL-3.0-or-later): no purchase, option licenses or seat limits. You can read how every number
  is computed, and change it.
- **Your own radio:** HackRF, RTL-SDR, USRP, bladeRF and the others [pysdrlib](https://github.com/Anonoei/pysdrlib)
  drives, chosen for the job.
- **Software only:** on a laptop, or on a headless machine by the antenna that you reach from a browser or over SSH
  ([running as a server](server.md)).
- **IQ playback:** analyze a recording with no hardware, and share the file and the layout ([sources](sources.md),
  [layouts](layouts.md)).
- **Your own plots and markers**, in Python ([extending](extending.md)).
- **Remote control** by SCPI over a TCP socket, HiSLIP or VXI-11.

## What it does not do

- **Traceable accuracy.** pyspecan is not a calibrated receiver. It can apply a level calibration you have and check
  readings against your requirements ([verification](verification.md)), but neither replaces a calibration.
- **Better RF than your radio.** The radio sets the frequency range, dynamic range, phase noise and image rejection. With
  little or no preselection and few bits, expect spurs and images that are not in your signal.
- **Guaranteed capture of short events.** A live view shows the newest block and skips what the computer had no time for.
  `--gapless` processes every sample delivered while the computer keeps up, and counts the losses it can see
  ([performance](performance.md)).
- **Compliance measurements.** There are no validated test packages for cellular, Wi-Fi or EMC standards. The EMI scan
  and quasi-peak detector are approximations, for screening with care
  ([detectors and CISPR weighting](plots.md#detectors-and-cispr-weighting)).
- **Vendor support:** no warranty or calibration service.

## In short

| Good fit | Use a bench analyzer |
| --- | --- |
| SDR development | Compliance sign-off |
| Finding and identifying signals | Production test with guaranteed limits |
| Remote monitoring | Anything that needs traceable numbers |
| Teaching | Bursts you must be certain to catch |
| Reviewing recordings | Signals beyond your radio's range or dynamic range |
| Checking a design before booking a test lab | |
