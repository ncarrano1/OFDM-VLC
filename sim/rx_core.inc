* ofdm_vlc RX chain core, shared by the rx_*.cir decks
* BPW34S (reverse biased ~3 V from filtered VBUS) -> OPA2365 ch B TIA (Rf 4.7k, Cf = two C0G caps in series)
* -> AC coupling -> 3 non-inverting x4.3 stages (U8B, U9A, U9B; DC gain 1) -> 51R/330pF anti-alias -> MS9280 AIN (1 Vpp centred on VMID)
* Top-level deck must define: params CPD, CFA, CFB, IPHDC, IAC and the S-to-NINV connection (loop break or short).

V3A V3A 0 3.3
* ---- photodiode bias: VBUS 5 V -> 1k -> 10 uF || 100 nF (cathode supply, ~3 V reverse bias)
VBUSR VBUSR 0 5
RPD VBUSR VPD 1k
CPDB1 VPD 0 10u Rser=5m
CPDB2 VPD 0 100n
* ---- BPW34S: photocurrent out of the anode into the summing node S, junction capacitance CPD
IPH VPD S DC {IPHDC} AC {IAC}
CPDJ S VPD {CPD}
* ---- TIA reference 2.0 V from 3.3 V (10k / 15k, 1 uF)
RVR1 V3A VREFT 10k
RVR2 VREFT 0 15k
CVR VREFT 0 1u
* ---- TIA: OPA2365 ch B
XUB VREFT NINV V3A 0 TIAO OPA365
RFB S TIAO 4.7k
CRFPAR S TIAO 0.05p
* feedback cap: two Basic C0G 0402 caps in series (no Basic C0G below 10 pF): Cf = CFA*CFB/(CFA+CFB)
* each 0402 pad pair adds ~0.05 pF of stray capacitance
CFA S CFM {CFA}
CFB CFM TIAO {CFB}
CFMS CFM 0 0.1p
* C0G insulation leakage, also gives the midpoint a DC path for the simulator
RCFM CFM TIAO 1G
* ---- DC readout to H750 PA0 (ADC1_INP16)
RDC TIAO PDDC 1k
CDC PDDC 0 100n
* ---- AC coupling to the gain chain, VMID = 1.65 V (2.2k/2.2k, 10 uF) = MS9280 mid-scale; also drives MS9280 MODE/REFTS/REFBS
RVM1 V3A VMID 2.2k
RVM2 VMID 0 2.2k
CVM VMID 0 10u
CAC TIAO G1I 22n
RBI G1I VMID 2.2k
* ---- three x4.3 non-inverting stages (3.3k / 1k); gain leg returned through 47 nF so DC gain = 1 (HPF ~3.4 kHz per stage)
* (3 stages, not 4: the TIA + 3 stages fill exactly two OPA2365 packages at the RX end of the board)
XG1 G1I G1N V3A 0 G1O OPA365
RF1 G1O G1N 3.3k
RG1 G1N G1C 1k
CG1 G1C 0 47n
XG2 G1O G2N V3A 0 G2O OPA365
RF2 G2O G2N 3.3k
RG2 G2N G2C 1k
CG2 G2C 0 47n
XG3 G2O G3N V3A 0 G3O OPA365
RF3 G3O G3N 3.3k
RG3 G3N G3C 1k
CG3 G3C 0 47n
* ---- anti-alias RC (51R Basic + 330p, ~9.5 MHz) into MS9280 AIN (CIN ~1 pF)
RAA G3O AIN 51
CAA AIN 0 330p
CADC AIN 0 1p
