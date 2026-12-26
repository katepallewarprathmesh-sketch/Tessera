# Tessera Sentry: what the mesh is actually for

Occupancy sensing, not digit reading. A Panasonic Grid-EYE (AMG8833) thermopile sensor is a
physical 8 by 8 grid of thermal pixels. The systolic mesh is an 8 by 8 grid of multipliers. The
sensor and the computer are the same geometry, which is the whole architectural argument: the
frame never has to be reshaped, packed, or moved anywhere before the first convolution runs.

## Why this is a product and digits are not

A digit reader with 1,928 weights competes with a phone camera that is already on the phone. An
occupancy sensor competes with a PIR switch, and beats it on the thing PIR is worst at: PIR cannot
see a person sitting still, which is most of the time a room is occupied. Buildings run HVAC and
lighting off schedules and PIR, and mis-set schedules waste 20 to 40 percent of the energy in a
commercial building. A thermal array answers "is someone in this room right now" in the dark, with
no camera and no image leaving the device, which is why it can be installed in a meeting room, a
care home bedroom, or a toilet without a privacy objection.

## The task, measured on real data

LINAIGE: 31,035 real frames, 10 fps, 5 sessions, 3 rooms, ceiling mounted, labelled 0 to 3 people.
https://www.kaggle.com/datasets/francescodaghero/linaige

Protocol: leave one session out, Session 1 always in training (the protocol the LINAIGE papers use),
so every number below comes from a room, a day and a room temperature the model never saw. Low
confidence frames are dropped in both training and test.

| held out session | room temp | 4 class acc | balanced acc | occupied F1 | empty called occupied | people missed |
|---|---|---|---|---|---|---|
| 2 | 30.6 C | 66.4 % | 74.9 % | **95.5 %** | 1.3 % | 8.5 % |
| 3 | 29.8 C | 88.8 % | 62.7 % | **87.8 %** | 1.0 % | 19.7 % |
| 4 | 30.6 C | 60.8 % | 61.5 % | **94.2 %** | 2.1 % | 10.0 % |
| 5 | 30.5 C | 77.1 % | 66.1 % | **93.5 %** | 2.6 % | 8.4 % |
| **mean** | | 73.3 +- 10.7 | 66.3 +- 5.3 | **92.7 +- 2.9** | 1.8 % | 11.7 % |

Read that honestly:

* **Presence works.** 92.7 percent F1 on rooms it has never seen, and an empty room is called
  occupied about 1 to 3 percent of the time.
* **Counting does not really work.** 66 percent balanced accuracy over four classes from a 1,928
  weight model. Published LINAIGE baselines reach 55 to 83 percent balanced accuracy with
  architecture search, so this is mid-pack, not a result. Ship presence, treat the count as a hint.
* Session 3 is the weak one: it is mostly empty, so the model has seen few empty rooms with people
  arriving, and it misses 20 percent of people. That is the failure to talk about, not hide.

## The hardware idea that this unlocks

The naive energy story is bad: 2,482 cycles per frame at 10 fps is 0.05 percent duty cycle, which
sounds free until you notice the sensor itself draws 4.5 mW and the inference is one part of the
budget. The interesting lever is not clock speed, it is **not running**.

Motion gate, measured on a held out session: average 4 frames in the readout, compare the average
with the one 4 frames back, and skip the whole network when the change is under a threshold.

| threshold | frames skipped | answer still correct when skipped | empty room frames skipped |
|---|---|---|---|
| 0.10 C | 0.0 % | n/a | 0.0 % |
| 0.15 C | 0.3 % | 100 % | 1.0 % |
| 0.20 C | 20.9 % | 97.8 % | 51.6 % |
| 0.30 C | **64.2 %** | **96.1 %** | **96.9 %** |

At 0.30 C the array runs 36 percent of the frames, and an empty room runs almost never. Average
cycles per frame falls from 2,482 to about 890, and the whole system still answers at 10 Hz.

The gate can be computed from the digitised frame the array already holds, not from
raw millivolts: reconstructing the motion signal from the 16 level quantised frames
correlates at 0.966 with the raw degree version, and at a 0.30 C threshold both skip
60.1 percent of the frames in the same session. Above the threshold the gate is
therefore free, which is what makes it a hardware block rather than an extra sensor.

Also worth stating plainly: the gate **cannot** work on single frames. Per pixel noise is about
0.3 C, the same size as a person's motion, so single frame gating skips 0 percent at any useful
threshold. Frame averaging in the readout is what makes the gate work, and that is a hardware
decision, not a software one.

## What still has to be built

1. RTL: `frame_acc.v` (integer frame accumulator), `motion_gate.v` (compare and hold), and an
   in-sensor row streaming input to `conv_window.v` so no full frame buffer is instantiated.
2. Cycle model that reports average cycles per frame with the gate, not just the worst case.
3. Page: the product view. Live stream of a real session, the mesh running only when it must, an
   empty room visibly costing nothing, and the building level readout (rooms occupied, fan/AC).
4. Keep the digit page as the arithmetic proof: it is a good bit-exactness workload, it is just not
   the product.

## Reproduction

```
python3 model/train_occupancy.py     # 4 fold leave-one-session-out, then the shipped model
```

Data is not committed (11 MB of CSV). Fetch it with `chip/data/GET_DATA.md`.
