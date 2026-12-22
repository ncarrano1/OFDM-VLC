"""Rate adaptation: the controller's rules (pure logic, fake clock) and the real modem moving between distances."""
import time

import pytest

from ofdm_vlc.link.node import Node
from ofdm_vlc.link.phyapi import load_phy, phy_available
from ofdm_vlc.link.rateadapt import CONV_LADDER, LDPC_LADDER, RateController, ladder_for
from ofdm_vlc.sim.medium import SimMedium
from tests.fakes import fake_phy
from tests.test_link import wait_for


class Link:
    """Feeds a controller one report a second."""

    def __init__(self, start=(1, 6)):
        self.t = 100.0
        self.c = RateController(LDPC_LADDER, start, self.t)
        self.tot = {}

    def report(self, snr, fer=0.0, n=50):
        self.t += 1.0
        key = "%d,%d" % self.c.rung.scheme
        a = self.tot.setdefault(key, [0, 0.0])
        a[0] += n
        a[1] += n * fer
        self.c.on_report({"snr_avg": snr, "schemes": {k: [v[0], v[1] / v[0], None, None] for k, v in self.tot.items()
                                                      if v[0]}}, self.t)
        return self.c.i


def test_ladder_is_ordered_and_matches_phys():
    for lad in (LDPC_LADDER, CONV_LADDER):
        assert all(a.snr_db < b.snr_db and a.max_payload <= b.max_payload for a, b in zip(lad, lad[1:]))
    assert ladder_for(fake_phy()) == list(CONV_LADDER)
    if phy_available():
        phy = load_phy()
        lad = ladder_for(phy)
        assert lad == list(LDPC_LADDER)
        eff = [{0: 1, 1: 2, 2: 4, 3: 6}[r.mod] * phy.FEC_SCHEMES[r.fec].rate for r in lad]
        assert eff == sorted(eff) and len(set(eff)) == len(eff)       # every rung is really faster


def test_climbs_after_two_reports_and_falls_at_once():
    k = Link()
    assert k.report(19.4) == 1                       # one good report is not enough
    assert k.report(19.4) == 7                       # 64-QAM 3/4 needs 17.6 + 1.5
    assert k.report(9.0) == 3                        # SNR fell: straight to 16-QAM 1/2
    assert k.report(1.0) == 0


def test_no_flapping_at_a_boundary():
    k = Link((2, 6))
    seen = {k.report(11.8 + 0.4 * (-1) ** j) for j in range(40)}      # 2/3 needs 10.8 + 1.5 to climb
    assert seen == {3}
    k = Link((2, 7))
    assert {k.report(11.8 + 0.4 * (-1) ** j) for j in range(40)} == {4}


def test_frame_losses_override_the_snr_table_and_back_off():
    k = Link((3, 8))
    k.report(19.4)
    k.report(19.4, fer=0.5)
    assert k.c.i == 6 and k.c.offset_db > 0.8        # 64-QAM 3/4 loses frames here although the SNR looks fine
    fails, last = [], k.c.i
    for _ in range(240):                             # that rung never works on this link
        i = k.report(19.4, fer=0.5 if k.c.i >= 7 else 0.0)
        if last >= 7 and i < 7:
            fails.append(k.t)
        last = i
    gaps = [b - a for a, b in zip(fails, fails[1:])]
    assert len(fails) <= 6 and gaps == sorted(gaps)  # tried again, less and less often


def test_silence_steps_down_and_pause_does_not():
    k = Link((3, 8))
    k.report(19.4)
    for _ in range(40):
        k.t += 0.5
        k.c.tick(k.t)
    assert k.c.i == 0 and "no report" in k.c.reason
    k = Link((3, 8))
    k.report(19.4)
    for _ in range(40):
        k.t += 0.5
        k.c.pause(k.t)
        k.c.tick(k.t)
    assert k.c.i == 7


def test_history_from_before_and_resets_are_ignored():
    c = RateController(LDPC_LADDER, (2, 6), 0.0)
    c.on_report({"snr_avg": 9.0, "schemes": {"2,6": [5000, 0.4, None, None]}}, 1.0)
    assert c.i == 3 and c.offset_db == 0.0
    c.on_report({"snr_avg": 9.0, "schemes": {"2,6": [20, 1.0, None, None]}}, 2.0)      # far end reset its counters
    assert c.i == 3
    c.on_report({"snr_avg": None, "schemes": {}}, 3.0)
    assert c.i == 3


def test_manual_mode_and_bit_loading_switch_auto_off():
    m = SimMedium(realtime=False, channel="ideal")
    n = Node(m.add_board("A"), "A", phy=fake_phy())
    try:
        n.set_auto_mode(True)
        assert n.auto_mode and n.snapshot().auto_mode
        n.set_tx_mode(1, 3)
        assert not n.auto_mode and n.tx_mode == (1, 3) and n.snapshot().auto_mode == ""
        n.set_auto_mode(True)
        n.set_loading_mode("auto")
        assert not n.auto_mode
        n.set_auto_mode(True)
        assert n.loading_mode == "off"
    finally:
        n.stop()
        m.close()


@pytest.mark.skipif(not phy_available(), reason="PHY incomplete")
def test_real_modem_follows_the_distance():
    m = SimMedium(fs=5e6, realtime=True, speed=0.25, seed=3)
    a, b = m.add_board("A"), m.add_board("B")
    na, nb = Node(a, "A"), Node(b, "B")
    try:
        m.set_distance(a, b, 0.9)
        for n in (na, nb):
            n.start(tx=True, rx=True)
        na.set_auto_mode(True)
        na.set_ber_test(True, [na.tx_mode])
        assert wait_for(lambda: na.tx_mode[0] == 3, 15), na.snapshot().events[-8:]         # 64-QAM close by
        m.set_distance(a, b, 1.7)
        assert wait_for(lambda: na.tx_mode[0] in (1, 2), 10), na.snapshot().events[-8:]    # less dense far away
        assert na.snapshot().ber_schedule == [na.tx_mode]
        time.sleep(3.0)
        nb.reset_stats()
        time.sleep(3.0)
        T = nb.snapshot().totals
        assert T["rx_ok"] > 20 and T.get("rx_crc_fail", 0) < 0.1 * T["rx_ok"]
    finally:
        na.stop()
        nb.stop()
        m.close()
