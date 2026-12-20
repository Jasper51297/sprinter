"""McRAPTOR over platform-level stops, with rRAPTOR range runs, compiled with numba.

- Rounds: round k finds what k trains reach, scanning only patterns that serve a station
  improved in round k − 1. Runs: one per seed, in order; labels persist between runs. A range
  search has one run per origin departure in the window, latest first. A single run
  (``single_run``, the run after the window) stands for every departure from its seed time on.
- Criteria: arrival (earlier), rounds (fewer), worst slack band (lower, when ``use_band``). A
  label is dropped when a *comparable* label at the same platform in the same or an earlier round
  is at least as good on arrival and band. Comparable: same inbound mode, and the arriving trip
  cannot matter for an official rule (a trip-specific favourable rule protects a label unless an
  arrival at least the rule horizon earlier exists; an unfavourable rule stops it dominating).
- Boarding: the earliest catchable trip of a pattern. At the origin of a range run also the later
  trips that leave at the same moment, which share its run. After a transfer, and at the origin
  of a single run, also later trips until one reaches the label's band without a rule that could
  hurt it further along; trips the diagnosis must keep (``keep_trips``); and later trips with a
  favourable rule further along while they can still beat the destination.
- Time range: per run, each pattern's trips are narrowed by binary search to those that leave
  between the run's start and ``board_until``; patterns without such trips are skipped, and a
  platform's patterns (numbered by first departure) are not scanned past the first that starts
  after ``board_until``.
- Modes: the patterns of a mode left out (``SearchSpec.modes_left_out``, decision D34) are never
  queued, so their trips are never boarded; a pattern's trips share one mode.
- Destination pruning: a label is dropped when a destination label with no more trains and no
  worse band arrives no later.
The order in which labels, route entries and patterns are visited decides ties, so changing it
changes which of two equally good journeys a search returns.

State lives in preallocated arrays (``State``); when one fills up the search stops with an
overflow code and ``search`` reruns it with four times the room (the search is deterministic, so
the answer is the same). Labels are rows of the label arrays; a label's parent is a row index
(-1 = none).

numba compiles the functions on first use in each process and keeps nothing on disk.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import NamedTuple

import numpy as np
from numba import njit

from ..time_ams import (
    DAY_S,
    PEAK_EVENING_END,
    PEAK_EVENING_START,
    PEAK_MORNING_END,
    PEAK_MORNING_START,
)
from ..types import F64, I32, I64, U8
from .needed import NeedArrays
from .timetable import RULE_FAV, RULE_UNFAV, TTArrays

# State.ints slots
_STATUS = 0
_LABELS = 1
_RUN = 2
_ST_RUNS = 3
_ST_ROUNDS = 4
_ST_LABELS = 5
_ST_BOARDINGS = 6
_POOL_TOP = 7
_NODE_TOP = 8
_MCOUNT0 = 9  # marked complexes on side 0 / side 1
_QUEUE = 11
_ROUTE = 12
_FOUND = 13
_SIDE = 14  # which side holds the previous round's marks
_SEEDS = 15
_N_INTS = 16

OVERFLOW_LABELS = 1
OVERFLOW_POOL = 2
OVERFLOW_ROUTE = 3
OVERFLOW_TARGETS = 4
OVERFLOW_FOUND = 5


def slack_band(slack_s: float) -> int:
    """0: slack ≥ 120 s, 1: 60–120 s, 2: 30–60 s, 3: 0–30 s."""
    return 0 if slack_s >= 120 else 1 if slack_s >= 60 else 2 if slack_s >= 30 else 3


_slack_band = njit(cache=False, nogil=True)(slack_band)


class Options(NamedTuple):
    use_band: bool
    max_trips: int
    target_complex: int
    target_event: int
    """-1 when the target is a complex."""
    skip: U8
    """Per complex: 1 = store no labels (the seeds' own station)."""
    exclude_trips: I32
    first_round_trips: I32
    keep_trips: I32
    restricted: bool
    last_origin_departure: float
    horizon: float
    """Rule horizon (official change bound); inf = unknown."""
    board_until: float
    single_run: bool
    """One run stands for every departure from its seed time on (see ``SearchSpec``)."""
    mode_allowed: U8
    """Per value of ``TTArrays.trip_mode_idx``: 1 = its trips may be boarded (decision D34)."""


class State(NamedTuple):
    ints: I64
    run_start: F64
    # Labels.
    lab_arr: F64
    lab_band: I32
    lab_round: I32
    lab_run: I32
    lab_platform: I32
    lab_trip: I32
    lab_board: I32
    lab_alight: I32
    lab_parent: I32
    lab_via: U8
    lab_dep: F64
    lab_cls: I32
    lab_flags: I32
    lab_dead: U8
    # Bags: per (round, platform) a segment of `pool`.
    bag_start: I32
    bag_len: I32
    bag_cap: I32
    pool: I32
    seed_platforms: I32
    # Destination labels per round.
    targets: I32
    target_len: I32
    # Labels added per complex in the previous / current round (linked lists, by side).
    fresh_head: I32
    fresh_tail: I32
    node_label: I32
    node_next: I32
    marked: U8
    marked_list: I32
    # Pattern queue.
    queue: I32
    queue_pos: I32
    queue_last: I32
    pat_run: I32
    pat_lo: I32
    pat_hi: I32
    # Route bag.
    rb_trip_pos: I32
    rb_trip: I32
    rb_band: I32
    rb_parent: I32
    rb_board: I32
    rb_dep: F64
    # Destination labels found, over all runs, in order.
    found: I32


def new_state(tt: TTArrays, n_complexes: int, max_trips: int, room: int) -> State:
    """Arrays for one search instance; ``room`` scales the growable parts."""
    n_platforms = len(tt.plat_pat_start) - 1
    n_patterns = len(tt.pat_start)
    k = max_trips + 1
    labels = 4096 * room
    i32 = np.int32
    return State(
        ints=np.zeros(_N_INTS, dtype=np.int64),
        run_start=np.zeros(1, dtype=np.float64),
        lab_arr=np.zeros(labels),
        lab_band=np.zeros(labels, dtype=i32),
        lab_round=np.zeros(labels, dtype=i32),
        lab_run=np.zeros(labels, dtype=i32),
        lab_platform=np.zeros(labels, dtype=i32),
        lab_trip=np.zeros(labels, dtype=i32),
        lab_board=np.zeros(labels, dtype=i32),
        lab_alight=np.zeros(labels, dtype=i32),
        lab_parent=np.zeros(labels, dtype=i32),
        lab_via=np.zeros(labels, dtype=np.uint8),
        lab_dep=np.zeros(labels),
        lab_cls=np.zeros(labels, dtype=i32),
        lab_flags=np.zeros(labels, dtype=i32),
        lab_dead=np.zeros(labels, dtype=np.uint8),
        bag_start=np.zeros(k * n_platforms, dtype=i32),
        bag_len=np.zeros(k * n_platforms, dtype=i32),
        bag_cap=np.zeros(k * n_platforms, dtype=i32),
        pool=np.zeros(8192 * room, dtype=i32),
        seed_platforms=np.zeros(64, dtype=i32),
        targets=np.zeros(k * 64 * room, dtype=i32),
        target_len=np.zeros(k, dtype=i32),
        fresh_head=np.full(2 * n_complexes, -1, dtype=i32),
        fresh_tail=np.full(2 * n_complexes, -1, dtype=i32),
        node_label=np.zeros(labels + 64, dtype=i32),
        node_next=np.zeros(labels + 64, dtype=i32),
        marked=np.zeros(2 * n_complexes, dtype=np.uint8),
        marked_list=np.zeros(2 * n_complexes, dtype=i32),
        queue=np.zeros(max(1, n_patterns), dtype=i32),
        queue_pos=np.full(max(1, n_patterns), -1, dtype=i32),
        queue_last=np.zeros(max(1, n_patterns), dtype=i32),
        pat_run=np.zeros(max(1, n_patterns), dtype=i32),
        pat_lo=np.zeros(max(1, n_patterns), dtype=i32),
        pat_hi=np.zeros(max(1, n_patterns), dtype=i32),
        rb_trip_pos=np.zeros(256 * room, dtype=i32),
        rb_trip=np.zeros(256 * room, dtype=i32),
        rb_band=np.zeros(256 * room, dtype=i32),
        rb_parent=np.zeros(256 * room, dtype=i32),
        rb_board=np.zeros(256 * room, dtype=i32),
        rb_dep=np.zeros(256 * room),
        found=np.zeros(1024 * room, dtype=i32),
    )


# ---------------------------------------------------------------------------------------------
# Europe/Amsterdam for the compiled search: time_ams.py on floats, with the same peak periods
# (tests/engine/test_basics.py checks that both give the same buckets and marks).
# ---------------------------------------------------------------------------------------------


@njit(cache=False, nogil=True)
def _days_from_civil(year: float, month: float, day: float) -> float:
    y = year - 1 if month <= 2 else year
    era = math.floor(y / 400)
    yoe = y - era * 400
    doy = math.floor((153 * (month + (-3 if month > 2 else 9)) + 2) / 5) + day - 1
    doe = yoe * 365 + math.floor(yoe / 4) - math.floor(yoe / 100) + doy
    return era * 146097 + doe - 719468


@njit(cache=False, nogil=True)
def _year_of_days(days: float) -> float:
    z = days + 719468
    era = math.floor(z / 146097)
    doe = z - era * 146097
    yoe = math.floor(
        (doe - math.floor(doe / 1460) + math.floor(doe / 36524) - math.floor(doe / 146096)) / 365
    )
    doy = doe - (365 * yoe + math.floor(yoe / 4) - math.floor(yoe / 100))
    mp = math.floor((5 * doy + 2) / 153)
    month = mp + 3 if mp < 10 else mp - 9
    return yoe + era * 400 + (1 if month <= 2 else 0)


@njit(cache=False, nogil=True)
def _last_sunday(year: float, month: float) -> float:
    last_day = (
        _days_from_civil(year + 1 if month == 12 else year, 1 if month == 12 else month + 1, 1) - 1
    )
    return last_day - (last_day + 4) % 7


@njit(cache=False, nogil=True)
def _offset(epoch: float) -> float:
    year = _year_of_days(math.floor(epoch / DAY_S))
    start = _last_sunday(year, 3) * DAY_S + 3600
    end = _last_sunday(year, 10) * DAY_S + 3600
    return 7200.0 if start <= epoch < end else 3600.0


@njit(cache=False, nogil=True)
def _local(epoch: float) -> tuple[float, float]:
    """(weekday, second of day) in Europe/Amsterdam."""
    local = epoch + _offset(epoch)
    days = math.floor(local / DAY_S)
    return (days + 4) % 7, local - days * DAY_S


@njit(cache=False, nogil=True)
def bucket_index(epoch: float) -> int:
    """0 weekday-peak, 1 weekday-offpeak, 2 weekend (time_ams.time_bucket)."""
    weekday, s = _local(epoch)
    if weekday == 0 or weekday == 6:
        return 2
    if (PEAK_MORNING_START <= s < PEAK_MORNING_END) or (PEAK_EVENING_START <= s < PEAK_EVENING_END):
        return 0
    return 1


@njit(cache=False, nogil=True)
def next_mark(epoch: float) -> float:
    weekday, s = _local(epoch)
    if weekday == 0 or weekday == 6:
        mark = float(DAY_S)
    elif s < PEAK_MORNING_START:
        mark = float(PEAK_MORNING_START)
    elif s < PEAK_MORNING_END:
        mark = float(PEAK_MORNING_END)
    elif s < PEAK_EVENING_START:
        mark = float(PEAK_EVENING_START)
    elif s < PEAK_EVENING_END:
        mark = float(PEAK_EVENING_END)
    else:
        mark = float(DAY_S)
    guess = epoch + (mark - s)
    return guess - (_offset(guess) - _offset(epoch))


# ---------------------------------------------------------------------------------------------
# Compiled search
#
# One function holds the whole search, with every array bound to a local variable once: numba
# reference-counts arrays it takes out of tuples or passes to functions, and in the inner loops
# that would cost more than the search itself. The sections below are, in order: a run from a
# seed, a round, scanning a pattern, alighting, creating a label, marking a station, boarding
# (four phases around one try), the change time of the pass's transfer model and adding a
# route entry. Small scalar-only helpers are separate functions.
# ---------------------------------------------------------------------------------------------


@njit(cache=False, nogil=True)
def _comparable(
    a_cls: int, a_trip: int, a_flags: int, a_arr: float,
    b_cls: int, b_trip: int, b_flags: int, b_arr: float, horizon: float,
) -> bool:  # fmt: skip
    """A label (a) may dominate another (b) at a platform: same class (inbound mode), and the
    arriving trip cannot matter for a rule: the same trip, or a has no unfavourable rule and b
    either has no favourable rule or arrives at least ``horizon`` later."""
    return a_cls == b_cls and (
        a_trip == b_trip
        or ((a_flags & RULE_UNFAV) == 0 and ((b_flags & RULE_FAV) == 0 or b_arr - a_arr >= horizon))
    )


@njit(cache=False, nogil=True)
def _kernel(
    tt: TTArrays, n: NeedArrays, o: Options, s: State,
    seed_platform: I32, seed_time: F64, seed_trip: I32, seed_via: U8,
) -> None:  # fmt: skip
    # -- the timetable
    arrival = tt.arrival
    departure = tt.departure
    pickup = tt.pickup
    drop_off = tt.drop_off
    trip_first = tt.trip_first
    platform_complex = tt.platform_complex
    complex_plat_start = tt.complex_plat_start
    complex_plats = tt.complex_plats
    pat_stop_start = tt.pat_stop_start
    pat_stops = tt.pat_stops
    pat_trip_start = tt.pat_trip_start
    pat_trips = tt.pat_trips
    plat_pat_start = tt.plat_pat_start
    plat_pat_pattern = tt.plat_pat_pattern
    plat_pat_pos = tt.plat_pat_pos
    trip_mode_idx = tt.trip_mode_idx
    event_rule_flags = tt.event_rule_flags
    fav_until = tt.fav_until
    unfav_until = tt.unfav_until
    next_fav = tt.next_fav
    trip_min_dep = tt.trip_min_dep
    trip_max_dep = tt.trip_max_dep
    pat_start = tt.pat_start
    # -- the transfer model
    kind = n.kind
    local_idx = n.local_idx
    complex_size = n.complex_size
    pair_base = n.pair_base
    movement = n.movement
    trip_mode = n.trip_mode
    platform_mode = n.platform_mode
    is_rail = n.is_rail
    gate_s = n.gates
    door_lead = n.door_lead
    conservative_change = n.conservative_change
    cross_mode_change = n.cross_mode_change
    standard_change = n.standard_change
    floor_movement = n.floor_movement
    f_alight = n.floor_alight
    f_reserve = n.floor_reserve
    rule_start = n.rule_start
    any_lo = n.any_lo
    rule_from = n.rule_from
    rule_to = n.rule_to
    rule_to_trip = n.rule_to_trip
    rule_type = n.rule_type
    rule_min = n.rule_min
    rule_level = n.rule_level
    n_rules = len(rule_from)
    p_alight = n.alight
    p_reserve = n.reserve
    respect = n.respect
    has_calibration = n.has_calibration
    alpha = n.alpha
    timed = n.timed
    beta = n.beta
    # -- the options
    use_band = o.use_band
    max_trips = o.max_trips
    target_complex = o.target_complex
    target_event = o.target_event
    skip = o.skip
    exclude_trips = o.exclude_trips
    first_round_trips = o.first_round_trips
    keep_trips = o.keep_trips
    n_keep = len(keep_trips)
    restricted = o.restricted
    last_origin_departure = o.last_origin_departure
    horizon = o.horizon
    board_until = o.board_until
    single_run = o.single_run
    mode_allowed = o.mode_allowed
    # -- the state
    ints = s.ints
    lab_arr = s.lab_arr
    lab_band = s.lab_band
    lab_round = s.lab_round
    lab_run = s.lab_run
    lab_platform = s.lab_platform
    lab_trip = s.lab_trip
    lab_board = s.lab_board
    lab_alight = s.lab_alight
    lab_parent = s.lab_parent
    lab_via = s.lab_via
    lab_dep = s.lab_dep
    lab_cls = s.lab_cls
    lab_flags = s.lab_flags
    lab_dead = s.lab_dead
    bag_start = s.bag_start
    bag_len = s.bag_len
    bag_cap = s.bag_cap
    pool = s.pool
    seed_platforms = s.seed_platforms
    targets = s.targets
    target_len = s.target_len
    fresh_head = s.fresh_head
    fresh_tail = s.fresh_tail
    node_label = s.node_label
    node_next = s.node_next
    marked = s.marked
    marked_list = s.marked_list
    queue = s.queue
    queue_pos = s.queue_pos
    queue_last = s.queue_last
    pat_run = s.pat_run
    pat_lo = s.pat_lo
    pat_hi = s.pat_hi
    rb_trip_pos = s.rb_trip_pos
    rb_trip = s.rb_trip
    rb_band = s.rb_band
    rb_parent = s.rb_parent
    rb_board = s.rb_board
    rb_dep = s.rb_dep
    found = s.found

    n_platforms = len(plat_pat_start) - 1
    half = len(marked) // 2  # marks and fresh lists: side 0 and side 1, one slot per complex
    width = len(targets) // len(target_len)
    label_cap = len(lab_arr)
    route_cap = len(rb_trip)
    side = 0  # the side holding the previous round's marks
    ints[_MCOUNT0] = 0
    ints[_MCOUNT0 + 1] = 0

    for run_i in range(len(seed_time)):
        # ---- a run from one seed ------------------------------------------------------------
        ints[_RUN] += 1
        run = ints[_RUN]
        ints[_ST_RUNS] += 1
        for i in range(ints[_SEEDS]):
            bag_len[seed_platforms[i]] = 0  # round-0 bags of the previous run's seed
        ints[_SEEDS] = 0
        node_top = 0
        run_start = seed_time[run_i]
        platform = seed_platform[run_i]
        seed = ints[_LABELS]
        if seed >= label_cap:
            ints[_STATUS] = OVERFLOW_LABELS
            return
        ints[_LABELS] = seed + 1
        lab_arr[seed] = run_start
        lab_band[seed] = 0
        lab_round[seed] = 0
        lab_run[seed] = run
        lab_platform[seed] = platform
        lab_trip[seed] = seed_trip[run_i]
        lab_board[seed] = -1
        lab_alight[seed] = -1
        lab_parent[seed] = -1
        lab_via[seed] = seed_via[run_i]
        lab_dep[seed] = run_start
        lab_cls[seed] = 0
        lab_flags[seed] = 0
        lab_dead[seed] = 0
        # bag push (round 0)
        b = platform
        cnt = bag_len[b]
        if cnt == bag_cap[b]:
            cap = 4 if cnt == 0 else 2 * cnt
            top = ints[_POOL_TOP]
            if top + cap > len(pool):
                ints[_STATUS] = OVERFLOW_POOL
                return
            for i in range(cnt):
                pool[top + i] = pool[bag_start[b] + i]
            bag_start[b] = top
            bag_cap[b] = cap
            ints[_POOL_TOP] = top + cap
        pool[bag_start[b] + cnt] = seed
        bag_len[b] = cnt + 1
        seed_platforms[0] = platform
        ints[_SEEDS] = 1
        # mark (next side), then swap: the seed's complex is the previous round's mark
        nxt_side = 1 - side
        c = platform_complex[platform]
        slot = nxt_side * half + c
        node_label[node_top] = seed
        node_next[node_top] = -1
        marked[slot] = 1
        marked_list[nxt_side * half + ints[_MCOUNT0 + nxt_side]] = c
        ints[_MCOUNT0 + nxt_side] += 1
        fresh_head[slot] = node_top
        fresh_tail[slot] = node_top
        node_top += 1
        # swap marks: clear the previous side, then it becomes the next one
        for i in range(ints[_MCOUNT0 + side]):
            slot = side * half + marked_list[side * half + i]
            marked[slot] = 0
            fresh_head[slot] = -1
            fresh_tail[slot] = -1
        ints[_MCOUNT0 + side] = 0
        side = nxt_side

        k = 1
        while k <= max_trips and ints[_MCOUNT0 + side] > 0:
            ints[_ST_ROUNDS] += 1
            nxt_side = 1 - side
            # ---- round: queue the patterns serving a station marked in the previous round --
            n_queue = 0
            for mi in range(ints[_MCOUNT0 + side]):
                c = marked_list[side * half + mi]
                for j in range(complex_plat_start[c], complex_plat_start[c + 1]):
                    q = complex_plats[j]
                    for m in range(plat_pat_start[q], plat_pat_start[q + 1]):
                        pat = plat_pat_pattern[m]
                        # A platform's patterns are in order of their first departure.
                        if pat_start[pat] > board_until:
                            break
                        # Decision D34: a pattern's trips share one mode; skip a mode left out.
                        if mode_allowed[trip_mode_idx[pat_trips[pat_trip_start[pat]]]] == 0:
                            continue
                        # Only patterns with a trip in this run's time range (computed once per
                        # run: the trips from the first that still leaves at or after the run's
                        # start somewhere, to the last that leaves at or before board_until
                        # somewhere; trips within a pattern never overtake, so both bounds are
                        # found by binary search).
                        if pat_run[pat] != run:
                            pat_run[pat] = run
                            lo = pat_trip_start[pat]
                            hi = pat_trip_start[pat + 1]
                            while lo < hi:
                                mid = (lo + hi) >> 1
                                if trip_max_dep[pat_trips[mid]] < run_start:
                                    lo = mid + 1
                                else:
                                    hi = mid
                            pat_lo[pat] = lo
                            hi = pat_trip_start[pat + 1]
                            while lo < hi:
                                mid = (lo + hi) >> 1
                                if trip_min_dep[pat_trips[mid]] <= board_until:
                                    lo = mid + 1
                                else:
                                    hi = mid
                            pat_hi[pat] = lo
                        if pat_lo[pat] >= pat_hi[pat]:
                            continue
                        pos = plat_pat_pos[m]
                        queued = queue_pos[pat]
                        if queued == -1:
                            queue[n_queue] = pat
                            n_queue += 1
                            queue_pos[pat] = pos
                            queue_last[pat] = pos
                        else:
                            queue_pos[pat] = min(queued, pos)
                            queue_last[pat] = max(queue_last[pat], pos)
            for qi in range(n_queue):
                pat = queue[qi]
                # ---- scan the pattern ------------------------------------------------------
                s0 = pat_stop_start[pat]
                n_stops = pat_stop_start[pat + 1] - s0
                n_route = 0
                last = queue_last[pat]
                start_pos = queue_pos[pat]
                queue_pos[pat] = -1
                for pos in range(start_pos, n_stops):
                    if n_route == 0 and pos > last:
                        break  # nothing boarded, and no later stop where anything could board
                    q = pat_stops[s0 + pos]
                    cq = platform_complex[q]
                    for e in range(n_route):
                        ev = trip_first[rb_trip[e]] + pos
                        if drop_off[ev] != 0:
                            continue
                        # ---- alight ----------------------------------------------------------
                        if skip[cq] == 1:
                            continue
                        arr = arrival[ev]
                        band = rb_band[e]
                        trip = rb_trip[e]
                        at_target = cq == target_complex if target_event < 0 else ev == target_event
                        dominated = False
                        for j in range(1, k + 1):
                            for i in range(target_len[j]):
                                t = targets[j * width + i]
                                if lab_arr[t] <= arr and lab_band[t] <= band:
                                    dominated = True
                                    break
                            if dominated:
                                break
                        if dominated:
                            continue
                        if not at_target:
                            # Labels of different inbound modes are not compared; time of day
                            # needs no class (the transfer models are FIFO-consistent).
                            cls = trip_mode_idx[trip]
                            flags = event_rule_flags[ev]
                            for j in range(k + 1):
                                bb = j * n_platforms + q
                                st = bag_start[bb]
                                for i in range(bag_len[bb]):
                                    lb = pool[st + i]
                                    if (
                                        lab_arr[lb] <= arr
                                        and lab_band[lb] <= band
                                        and _comparable(
                                            lab_cls[lb], lab_trip[lb], lab_flags[lb], lab_arr[lb],
                                            cls, trip, flags, arr, horizon,
                                        )
                                    ):  # fmt: skip
                                        dominated = True
                                        break
                                if dominated:
                                    break
                            if dominated:
                                continue
                        else:
                            cls = 0
                            flags = 0
                        # ---- label -----------------------------------------------------------
                        lbl = ints[_LABELS]
                        if lbl >= label_cap or node_top >= len(node_label) - 1:
                            ints[_STATUS] = OVERFLOW_LABELS
                            return
                        ints[_LABELS] = lbl + 1
                        ints[_ST_LABELS] += 1
                        lab_arr[lbl] = arr
                        lab_band[lbl] = band
                        lab_round[lbl] = k
                        lab_run[lbl] = run
                        lab_platform[lbl] = q
                        lab_trip[lbl] = trip
                        lab_board[lbl] = rb_board[e]
                        lab_alight[lbl] = ev
                        lab_parent[lbl] = rb_parent[e]
                        lab_via[lbl] = 0
                        lab_dep[lbl] = rb_dep[e]
                        lab_cls[lbl] = cls
                        lab_flags[lbl] = flags
                        lab_dead[lbl] = 0
                        if at_target:
                            w = 0
                            for i in range(target_len[k]):
                                t = targets[k * width + i]
                                if not (arr <= lab_arr[t] and band <= lab_band[t]):
                                    targets[k * width + w] = t
                                    w += 1
                            if w >= width:
                                ints[_STATUS] = OVERFLOW_TARGETS
                                return
                            targets[k * width + w] = lbl
                            target_len[k] = w + 1
                            f = ints[_FOUND]
                            if f >= len(found):
                                ints[_STATUS] = OVERFLOW_FOUND
                                return
                            found[f] = lbl
                            ints[_FOUND] = f + 1
                            continue
                        bb = k * n_platforms + q
                        st = bag_start[bb]
                        w = 0
                        for i in range(bag_len[bb]):
                            lb = pool[st + i]
                            if not (
                                arr <= lab_arr[lb]
                                and band <= lab_band[lb]
                                and _comparable(
                                    cls, trip, flags, arr, lab_cls[lb], lab_trip[lb],
                                    lab_flags[lb], lab_arr[lb], horizon,
                                )
                            ):  # fmt: skip
                                pool[st + w] = lb
                                w += 1
                            else:
                                lab_dead[lb] = 1
                        bag_len[bb] = w
                        cnt = w
                        if cnt == bag_cap[bb]:
                            cap = 4 if cnt == 0 else 2 * cnt
                            top = ints[_POOL_TOP]
                            if top + cap > len(pool):
                                ints[_STATUS] = OVERFLOW_POOL
                                return
                            for i in range(cnt):
                                pool[top + i] = pool[bag_start[bb] + i]
                            bag_start[bb] = top
                            bag_cap[bb] = cap
                            ints[_POOL_TOP] = top + cap
                        pool[bag_start[bb] + cnt] = lbl
                        bag_len[bb] = cnt + 1
                        # ---- mark --------------------------------------------------------------
                        slot = nxt_side * half + cq
                        node_label[node_top] = lbl
                        node_next[node_top] = -1
                        if marked[slot] == 0:
                            marked[slot] = 1
                            marked_list[nxt_side * half + ints[_MCOUNT0 + nxt_side]] = cq
                            ints[_MCOUNT0 + nxt_side] += 1
                            fresh_head[slot] = node_top
                        else:
                            node_next[fresh_tail[slot]] = node_top
                        fresh_tail[slot] = node_top
                        node_top += 1
                    # Board from the labels this run added at this station in the previous round.
                    if pos >= n_stops - 1:
                        continue
                    node = fresh_head[side * half + cq]
                    while node != -1:
                        label = node_label[node]
                        node = node_next[node]
                        if lab_dead[label] == 1:
                            continue
                        # ---- board: four phases around one try -------------------------------
                        end = pat_hi[pat]
                        lo = pat_lo[pat]
                        hi = end
                        larr = lab_arr[label]
                        while lo < hi:
                            mid = (lo + hi) >> 1
                            if departure[trip_first[pat_trips[mid]] + pos] < larr:
                                lo = mid + 1
                            else:
                                hi = mid
                        ltrip = lab_trip[label]
                        lband = lab_band[label]
                        lplat = lab_platform[label]
                        transfer = ltrip >= 0 or lab_via[label] == 1
                        # Later trips are tried after a transfer, and at the origin of a single
                        # run, whose later departures have no run of their own.
                        later_too = transfer or single_run
                        phase = 1
                        i = lo
                        tp = end
                        first = -1
                        bound = -1.0
                        tie_dep = 0.0
                        while True:
                            if phase == 1:
                                # The earliest catchable trip; with later_too, later ones too
                                # while they improve the band, until one reaches the label's own
                                # band without a rule that could hurt it further along.
                                if i >= end:
                                    tp = end
                                    if not later_too:
                                        break
                                    phase = 2
                                    i = tp + 1
                                    continue
                            elif phase == 4:
                                # From the origin of a range run: the later trips that leave
                                # this stop at the same moment as the boarded one. The range has
                                # a run for each distinct departure time, so they have no run of
                                # their own, and a trip-specific rule further along can make any
                                # of them the better train. A route entry covers each one that
                                # no rule sets apart from an earlier entry's trip.
                                if i >= end or departure[trip_first[pat_trips[i]] + pos] != tie_dep:
                                    break
                            elif phase == 2:
                                # Diagnosis: a trip that must stay reachable, later on this pattern.
                                if n_keep == 0 or i >= end:
                                    phase = 3
                                    first = pat_trips[tp] if tp < len(pat_trips) else -1
                                    i = tp + 1
                                    continue
                                kept = False
                                for x in range(n_keep):
                                    if keep_trips[x] == pat_trips[i]:
                                        kept = True
                                        break
                                if not kept:
                                    i += 1
                                    continue
                            else:
                                # Later trips with a favourable official rule further along,
                                # while they can still beat the destination and are not a rule
                                # horizon behind the boarded one at every later stop.
                                if i >= end:
                                    break
                                i = next_fav[trip_first[pat_trips[i]] + pos]
                                if i >= end:
                                    break
                                later = pat_trips[i]
                                behind = horizon != math.inf
                                if behind:
                                    a0 = trip_first[first]
                                    b0 = trip_first[later]
                                    for stp in range(pos + 1, n_stops):
                                        if arrival[b0 + stp] - arrival[a0 + stp] < horizon:
                                            behind = False
                                            break
                                if behind:
                                    break
                                if bound < 0:
                                    bound = math.inf
                                    for j in range(1, k + 1):
                                        for x in range(target_len[j]):
                                            t = targets[j * width + x]
                                            if lab_band[t] <= lband and lab_arr[t] < bound:
                                                bound = lab_arr[t]
                                if departure[trip_first[later] + pos] >= bound:
                                    break
                            # ---- try pattern trip i: the band, -1 (cannot board) or -2 (leaves
                            # after board_until, or at the origin after last_origin_departure)
                            result = -1
                            trip = pat_trips[i]
                            ok = trip != ltrip
                            if ok and restricted:
                                for x in range(len(exclude_trips)):
                                    if exclude_trips[x] == trip:
                                        ok = False
                                if ok and k == 1 and len(first_round_trips) > 0:
                                    ok = False
                                    for x in range(len(first_round_trips)):
                                        if first_round_trips[x] == trip:
                                            ok = True
                            ev = trip_first[trip] + pos
                            if ok and pickup[ev] != 0:
                                ok = False
                            if ok:
                                dep = departure[ev]
                                if dep > board_until or (
                                    not transfer and dep > last_origin_departure
                                ):
                                    result = -2
                                else:
                                    ints[_ST_BOARDINGS] += 1
                                    band = lband
                                    if transfer:
                                        # ---- needed: the pass's transfer model ------------
                                        frm = lplat
                                        cf = platform_complex[frm]
                                        in_mode = (
                                            trip_mode[ltrip] if ltrip >= 0 else platform_mode[frm]
                                        )
                                        out_mode = trip_mode[trip]
                                        # conservative (rules most specific first, then defaults)
                                        cons = math.nan
                                        if cf == platform_complex[q]:
                                            rlo = rule_start[ltrip] if ltrip >= 0 else 0
                                            rhi = rule_start[ltrip + 1] if ltrip >= 0 else 0
                                            decided = False
                                            if rlo != rhi or any_lo < n_rules:
                                                for level in range(2, -1, -1):
                                                    rkind = 0  # 0 none, 1 seconds, 2 forbidden
                                                    rsec = 0.0
                                                    for part in range(2):
                                                        a_lo = rlo if part == 0 else any_lo
                                                        a_hi = rhi if part == 0 else n_rules
                                                        for r in range(a_lo, a_hi):
                                                            if rkind == 2:
                                                                break
                                                            if (
                                                                rule_from[r] != frm
                                                                or rule_to[r] != q
                                                                or rule_level[r] != level
                                                            ):
                                                                continue
                                                            if (
                                                                rule_to_trip[r] != -1
                                                                and rule_to_trip[r] != trip
                                                            ):
                                                                continue
                                                            if rule_type[r] == 3:
                                                                rkind = 2
                                                                continue
                                                            if rule_type[r] == 2:
                                                                sec = rule_min[r]
                                                                if math.isnan(sec):
                                                                    continue
                                                            elif level > 0:
                                                                sec = 0.0
                                                            else:
                                                                continue
                                                            if rkind == 0 or sec > rsec:
                                                                rkind = 1
                                                                rsec = sec
                                                    if rkind == 2:
                                                        decided = True
                                                        break
                                                    if rkind == 1:
                                                        cons = rsec
                                                        decided = True
                                                        break
                                            if not decided:
                                                cons = cross_mode_change
                                                station = False
                                                if in_mode == out_mode:
                                                    if is_rail[in_mode] == 1 and not math.isnan(
                                                        standard_change[cf]
                                                    ):
                                                        cons = standard_change[cf]
                                                        station = True
                                                    elif not math.isnan(
                                                        conservative_change[in_mode]
                                                    ):
                                                        cons = conservative_change[in_mode]
                                                if not station:
                                                    # Decision M18: never less than the relaxed
                                                    # profile needs (ConservativeModel.floor_s).
                                                    fsize = complex_size[cf]
                                                    fpair = (
                                                        pair_base[cf]
                                                        + local_idx[frm] * fsize
                                                        + local_idx[q]
                                                    )
                                                    floor = (
                                                        f_alight
                                                        + gate_s[in_mode, out_mode]
                                                        + door_lead[out_mode]
                                                        + f_reserve
                                                        + floor_movement[fpair]
                                                    )
                                                    if floor > cons:
                                                        cons = floor
                                        needed = cons
                                        if kind != 0 and cf == platform_complex[q]:
                                            # personal (FIFO-consistent calibration)
                                            size = complex_size[cf]
                                            pair = (
                                                pair_base[cf] + local_idx[frm] * size + local_idx[q]
                                            )
                                            mv = movement[pair]
                                            gates = gate_s[in_mode, out_mode]
                                            door = door_lead[out_mode] if respect else 0.0
                                            fixed = p_alight + gates + door + p_reserve
                                            if not has_calibration:
                                                pers = fixed + mv
                                            elif timed[pair] == 0:
                                                pers = fixed + 0.0 + max(0.0, alpha * mv + 0.0)
                                            else:
                                                best_wait = 0.0
                                                best_cal = max(
                                                    0.0,
                                                    alpha * mv
                                                    + beta[pair * 3 + bucket_index(larr)],
                                                )
                                                tm = next_mark(larr)
                                                while tm - larr < best_wait + best_cal:
                                                    walk = max(
                                                        0.0,
                                                        alpha * mv
                                                        + beta[pair * 3 + bucket_index(tm)],
                                                    )
                                                    if tm - larr + walk < best_wait + best_cal:
                                                        best_wait = tm - larr
                                                        best_cal = walk
                                                    tm = next_mark(tm)
                                                pers = fixed + best_wait + best_cal
                                            if kind == 2 or math.isnan(cons):
                                                needed = pers
                                            else:
                                                needed = min(pers, cons)
                                        slack = (
                                            math.nan if math.isnan(needed) else dep - larr - needed
                                        )
                                        # `not slack >= 0` also refuses NaN.
                                        if not slack >= 0:
                                            result = -1
                                            band = -1
                                        elif use_band:
                                            band = max(band, _slack_band(slack))
                                    if band >= 0:
                                        # ---- add a route entry ---------------------------------
                                        origin = (
                                            lab_round[label] == 0
                                            and lab_via[label] == 0
                                            and ltrip < 0
                                        )
                                        rdep = departure[ev] if origin else lab_dep[label]
                                        covered = False
                                        for e in range(n_route):
                                            if rb_trip_pos[e] <= i and rb_band[e] <= band:
                                                # Does entry e's trip make `trip` redundant from
                                                # this stop on?
                                                earlier = rb_trip[e]
                                                cov = earlier == trip
                                                if not cov:
                                                    blocked = False
                                                    for x in range(n_keep):
                                                        if keep_trips[x] == trip:
                                                            blocked = True
                                                    if not blocked and unfav_until[earlier] <= pos:
                                                        fu = fav_until[trip]
                                                        cov = fu <= pos
                                                        if not cov and horizon != math.inf:
                                                            cov = True
                                                            a0 = trip_first[earlier]
                                                            b0 = trip_first[trip]
                                                            for stp in range(pos + 1, fu + 1):
                                                                if (
                                                                    event_rule_flags[b0 + stp]
                                                                    & RULE_FAV
                                                                ) == 0:
                                                                    continue
                                                                if (
                                                                    arrival[b0 + stp]
                                                                    - arrival[a0 + stp]
                                                                    < horizon
                                                                ):
                                                                    cov = False
                                                                    break
                                                if cov:
                                                    covered = True
                                                    break
                                        if not covered:
                                            w = 0
                                            for e in range(n_route):
                                                replaced = False
                                                if i <= rb_trip_pos[e] and band <= rb_band[e]:
                                                    # Does `trip` make entry e's trip redundant
                                                    # from this stop on?
                                                    later = rb_trip[e]
                                                    replaced = trip == later
                                                    if not replaced:
                                                        blocked = False
                                                        for x in range(n_keep):
                                                            if keep_trips[x] == later:
                                                                blocked = True
                                                        if not blocked and unfav_until[trip] <= pos:
                                                            fu = fav_until[later]
                                                            replaced = fu <= pos
                                                            if not replaced and horizon != math.inf:
                                                                replaced = True
                                                                a0 = trip_first[trip]
                                                                b0 = trip_first[later]
                                                                for stp in range(pos + 1, fu + 1):
                                                                    if (
                                                                        event_rule_flags[b0 + stp]
                                                                        & RULE_FAV
                                                                    ) == 0:
                                                                        continue
                                                                    if (
                                                                        arrival[b0 + stp]
                                                                        - arrival[a0 + stp]
                                                                        < horizon
                                                                    ):
                                                                        replaced = False
                                                                        break
                                                if not replaced:
                                                    rb_trip_pos[w] = rb_trip_pos[e]
                                                    rb_trip[w] = rb_trip[e]
                                                    rb_band[w] = rb_band[e]
                                                    rb_parent[w] = rb_parent[e]
                                                    rb_board[w] = rb_board[e]
                                                    rb_dep[w] = rb_dep[e]
                                                    w += 1
                                            if w >= route_cap:
                                                ints[_STATUS] = OVERFLOW_ROUTE
                                                return
                                            rb_trip_pos[w] = i
                                            rb_trip[w] = trip
                                            rb_band[w] = band
                                            rb_parent[w] = label
                                            rb_board[w] = ev
                                            rb_dep[w] = rdep
                                            n_route = w + 1
                                        result = band
                            # ---- what the try's result means in each phase --------------------
                            if phase == 1:
                                if result == -2:
                                    break
                                if result >= 0 and (
                                    not later_too
                                    or (result <= lband and unfav_until[pat_trips[i]] <= pos)
                                ):
                                    tp = i
                                    if not later_too:
                                        phase = 4
                                        tie_dep = departure[trip_first[pat_trips[i]] + pos]
                                        i = tp + 1
                                        continue
                                    phase = 2
                                    i = tp + 1
                                    continue
                                i += 1
                            elif phase == 2:
                                if result == -2:
                                    phase = 3
                                    first = pat_trips[tp] if tp < len(pat_trips) else -1
                                    i = tp + 1
                                    continue
                                i += 1
                            else:  # phases 3 and 4
                                if result == -2:
                                    break
                                i += 1
            # swap marks
            for i in range(ints[_MCOUNT0 + side]):
                slot = side * half + marked_list[side * half + i]
                marked[slot] = 0
                fresh_head[slot] = -1
                fresh_tail[slot] = -1
            ints[_MCOUNT0 + side] = 0
            side = nxt_side
            k += 1
        # end of the run: clear the remaining marks
        for i in range(ints[_MCOUNT0 + side]):
            slot = side * half + marked_list[side * half + i]
            marked[slot] = 0
            fresh_head[slot] = -1
            fresh_tail[slot] = -1
        ints[_MCOUNT0 + side] = 0


# ---------------------------------------------------------------------------------------------
# Python side
# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Seed:
    platform: int
    time: float
    inbound_trip: int
    via_transfer: bool


@dataclass(frozen=True, slots=True)
class Label:
    """A destination label (row ``idx`` of the search's label arrays)."""

    idx: int
    arr: float
    band: int
    round: int
    dep: float


@dataclass(frozen=True, slots=True, eq=False)
class SearchOutcome:
    found: tuple[Label, ...]
    """Destination labels of every run, in order."""
    state: State
    runs: int
    rounds: int
    labels: int
    boardings: int


@dataclass(frozen=True, slots=True)
class SearchSpec:
    """Everything that defines one search instance besides the timetable and the model."""

    use_band: bool
    max_trips: int
    target_complex: int = -1
    target_event: int = -1
    skip_complexes: tuple[int, ...] = ()
    exclude_trips: tuple[int, ...] = ()
    first_round_trips: tuple[int, ...] = ()
    keep_trips: tuple[int, ...] = ()
    last_origin_departure: float = math.inf
    rule_horizon_s: float = math.inf
    board_until: float = math.inf
    single_run: bool = False
    """One run stands for every departure from its seed time on (the run after the query
    window), so at the origin it boards as after a transfer: also later trips that an official
    rule further along can make better."""
    modes_left_out: tuple[int, ...] = ()
    """Values of ``TTArrays.trip_mode_idx`` whose trips are never boarded (decision D34)."""


def mode_allowed(left_out: tuple[int, ...]) -> U8:
    """Per mode index (``TTArrays.trip_mode_idx`` is uint8): 1 unless the index is left out."""
    allowed = np.ones(256, dtype=np.uint8)
    for m in left_out:
        allowed[m] = 0
    return allowed


def search(
    tt: TTArrays, n: NeedArrays, n_complexes: int, spec: SearchSpec, seeds: list[Seed]
) -> SearchOutcome:
    """One search instance with one run per seed, in order. On an overflow code the search is
    rerun from scratch with four times the room."""
    skip = np.zeros(n_complexes, dtype=np.uint8)
    for c in spec.skip_complexes:
        skip[c] = 1
    options = Options(
        use_band=spec.use_band,
        max_trips=spec.max_trips,
        target_complex=spec.target_complex,
        target_event=spec.target_event,
        skip=skip,
        exclude_trips=np.array(spec.exclude_trips, dtype=np.int32),
        first_round_trips=np.array(spec.first_round_trips, dtype=np.int32),
        keep_trips=np.array(spec.keep_trips, dtype=np.int32),
        restricted=bool(spec.exclude_trips or spec.first_round_trips),
        last_origin_departure=float(spec.last_origin_departure),
        horizon=float(spec.rule_horizon_s),
        board_until=float(spec.board_until),
        single_run=spec.single_run,
        mode_allowed=mode_allowed(spec.modes_left_out),
    )
    platforms = np.array([sd.platform for sd in seeds], dtype=np.int32)
    times = np.array([sd.time for sd in seeds], dtype=np.float64)
    trips = np.array([sd.inbound_trip for sd in seeds], dtype=np.int32)
    vias = np.array([1 if sd.via_transfer else 0 for sd in seeds], dtype=np.uint8)
    room = 8
    while True:
        state = new_state(tt, n_complexes, spec.max_trips, room)
        _kernel(tt, n, options, state, platforms, times, trips, vias)
        if state.ints[_STATUS] == 0:
            break
        room *= 4
    count = int(state.ints[_FOUND])
    found = tuple(
        Label(
            idx=int(i),
            arr=float(state.lab_arr[i]),
            band=int(state.lab_band[i]),
            round=int(state.lab_round[i]),
            dep=float(state.lab_dep[i]),
        )
        for i in state.found[:count]
    )
    return SearchOutcome(
        found=found,
        state=state,
        runs=int(state.ints[_ST_RUNS]),
        rounds=int(state.ints[_ST_ROUNDS]),
        labels=int(state.ints[_ST_LABELS]),
        boardings=int(state.ints[_ST_BOARDINGS]),
    )
