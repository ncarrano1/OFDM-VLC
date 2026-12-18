"""FEC schemes: round trips, lengths, error correction, stable ids."""
import numpy as np
import pytest

from ofdm_vlc.phy.fec import (FEC_CONV12, FEC_CONV23, FEC_CONV34, FEC_HAMMING74, FEC_LDPC12, FEC_LDPC34, FEC_NONE,
                              FEC_REP3, FEC_RS_CONV, FEC_SCHEMES, conv, rs)

RNG = np.random.RandomState(1234)


def _bits(k):
    return RNG.randint(0, 2, k).astype(np.uint8)


def _awgn_llr(coded, esn0_db, rng):
    """BPSK (bit 1 -> +1) over AWGN, exact LLRs (llr > 0 means 0)."""
    s = 2.0 * coded - 1.0
    sigma = np.sqrt(0.5 / 10 ** (esn0_db / 10))
    y = s + sigma * rng.randn(s.size)
    return (-2.0 * y / sigma ** 2).astype(np.float32)


def test_ids_and_names_are_stable():
    expected = {0: "none", 1: "repetition-3", 2: "Hamming(7,4)", 3: "convolutional r=1/2", 4: "convolutional r=2/3",
                5: "convolutional r=3/4", 6: "LDPC r=1/2", 7: "LDPC r=2/3", 8: "LDPC r=3/4", 9: "LDPC r=5/6",
                10: "RS(255,223) + conv r=1/2"}
    assert {k: v.name for k, v in FEC_SCHEMES.items()} == expected
    for k, v in FEC_SCHEMES.items():
        assert v.id == k and v.description and 0 < v.rate <= 1


@pytest.mark.parametrize("fid", sorted(FEC_SCHEMES))
@pytest.mark.parametrize("k", [8, 40, 1000, 8 * 8196])
def test_roundtrip_noiseless(fid, k):
    sch = FEC_SCHEMES[fid]
    b = _bits(k)
    c = sch.encode(b)
    assert c.dtype == np.uint8 and c.size == sch.n_coded(k)
    d = sch.decode((1.0 - 2.0 * c).astype(np.float32) * 3.0, k)
    assert np.array_equal(d, b)


@pytest.mark.parametrize("fid,rate", [(FEC_CONV12, 1 / 2), (FEC_CONV23, 2 / 3), (FEC_CONV34, 3 / 4),
                                      (FEC_LDPC12, 1 / 2), (FEC_LDPC34, 3 / 4)])
def test_code_rates(fid, rate):
    k = 9720
    n = FEC_SCHEMES[fid].n_coded(k)
    assert abs(k / n - rate) < 0.01


def test_conv_soft_beats_hard_and_corrects():
    rng = np.random.RandomState(7)
    sch = FEC_SCHEMES[FEC_CONV12]
    b = _bits(20000)
    c = sch.encode(b)
    llr = _awgn_llr(c, 1.0, rng)                    # Es/N0 1 dB = Eb/N0 4 dB at r = 1/2
    soft = np.count_nonzero(sch.decode(llr, b.size) != b)
    hard = np.count_nonzero(sch.decode(llr, b.size, hard=True) != b)
    raw = np.count_nonzero((llr[: c.size] < 0) != c)
    assert raw > 1000                                # plenty of channel errors ...
    assert soft == 0                                 # ... all corrected by soft Viterbi
    assert hard > soft                               # hard decisions lose ~2 dB


def test_conv_parallel_segments_match_single_segment():
    rng = np.random.RandomState(3)
    b = _bits(3 * conv.SEG + 123)
    c = conv.encode(b, (3, 4))
    llr = _awgn_llr(c, 4.0, rng)
    full = conv.decode(llr, b.size, (3, 4))
    old = conv.SEG
    try:
        conv.SEG = 10 ** 9                          # one segment = textbook Viterbi
        ref = conv.decode(llr, b.size, (3, 4))
    finally:
        conv.SEG = old
    assert np.array_equal(full, ref)


def test_puncture_patterns():
    k = 600
    assert conv.coded_length(k, (1, 2)) == 2 * (k + 6)
    assert conv.coded_length(k, (2, 3)) == int(np.ceil(2 * (k + 6) * 3 / 4))
    assert conv.coded_length(k, (3, 4)) == int(np.ceil(2 * (k + 6) * 4 / 6))


def test_ldpc_structure_and_correction():
    for fid in (6, 7, 8, 9):
        code = FEC_SCHEMES[fid].code
        s = _bits(code.k)
        cw = np.concatenate([s, code.encode_block(s)])
        assert code.syndrome_ok(cw)
        cw2 = cw.copy()
        cw2[5] ^= 1
        assert not code.syndrome_ok(cw2)
        # girth >= 6: no two info columns share two rows, no column uses adjacent rows
        pairs = set()
        weights = [len(c) for c in code.cols]
        assert set(weights) == {3, 8} and abs(weights.count(8) / len(weights) - 0.2) < 0.01
        for col in code.cols:
            assert np.all(np.diff(np.sort(col)) > 1)
            for a in range(len(col)):
                for b in range(a + 1, len(col)):
                    p = (col[a], col[b])
                    assert p not in pairs
                    pairs.add(p)
    rng = np.random.RandomState(11)
    sch = FEC_SCHEMES[FEC_LDPC12]
    b = _bits(4 * 972 - 100)                          # 4 codewords, last one shortened
    c = sch.encode(b)
    llr = _awgn_llr(c, -0.5, rng)                     # Eb/N0 2.5 dB: ~10 % raw bit errors
    assert np.count_nonzero((llr < 0) != c) > 500
    assert np.array_equal(sch.decode(llr, b.size), b)


def test_rs_corrects_up_to_16_bytes():
    rng = np.random.RandomState(5)
    data = rng.randint(0, 256, 223).astype(np.uint8)
    cw = rs.encode_block(data)
    for ne in (1, 8, 16):
        bad = cw.copy()
        pos = rng.choice(255, ne, replace=False)
        bad[pos] ^= rng.randint(1, 256, ne).astype(np.uint8)
        out, n = rs.decode_block(bad)
        assert n == ne and np.array_equal(out, data)
    bad = cw.copy()
    bad[rng.choice(255, 17, replace=False)] ^= 0x33
    out, n = rs.decode_block(bad)
    assert n == -1
    short = rng.randint(0, 256, 37).astype(np.uint8)
    cw = rs.encode_block(short)
    cw[[0, 9, 40, 68]] ^= 0x81
    out, n = rs.decode_block(cw)
    assert n == 4 and np.array_equal(out, short)


def test_rs_conv_fixes_viterbi_bursts():
    rng = np.random.RandomState(9)
    sch = FEC_SCHEMES[FEC_RS_CONV]
    b = _bits(8 * 4000)
    c = sch.encode(b)
    llr = _awgn_llr(c, -1.0, rng)                     # Eb/N0 2 dB: the Viterbi decoder alone leaves errors
    # what the inner (convolutional) code carried: interleaved RS codewords
    data = np.packbits(b, bitorder="little")
    sizes = rs.block_sizes(data.size)
    cws, pos = [], 0
    for s in sizes:
        cws.append(rs.encode_block(data[pos:pos + s]))
        pos += s
    inner = np.unpackbits(np.concatenate(cws)[rs.interleave_order([s + 32 for s in sizes])], bitorder="little")
    conv_only = conv.decode(llr, inner.size, (1, 2))
    assert np.count_nonzero(conv_only != inner) > 0
    assert np.array_equal(sch.decode(llr, b.size), b)
    assert sch.last_failures == 0 and sch.last_corrected > 0


def test_hamming_and_repetition():
    rng = np.random.RandomState(2)
    h = FEC_SCHEMES[FEC_HAMMING74]
    b = _bits(400)
    c = h.encode(b)
    llr = (1.0 - 2.0 * c).astype(np.float32)
    llr[::7] *= -1                                    # one hard error in every codeword
    assert np.array_equal(h.decode(llr, b.size, hard=True), b)
    r = FEC_SCHEMES[FEC_REP3]
    c = r.encode(b)
    llr = (1.0 - 2.0 * c).astype(np.float32)
    llr[: b.size] *= -1                               # first copy entirely wrong: majority still right
    assert np.array_equal(r.decode(llr, b.size, hard=True), b)
    n = FEC_SCHEMES[FEC_NONE]
    assert np.array_equal(n.decode((1.0 - 2.0 * b).astype(np.float32), b.size), b)
    assert rng is not None
