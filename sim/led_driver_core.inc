* ofdm_vlc TX chain core, shared by the led_driver_*.cir decks
* MS9708 IOUTA -> doubly terminated 3rd-order LC recon filter -> OPA2365 ch A
* -> 4x MMBT2222A V-to-I (one per LED) -> 4x red 2835 LEDs from filtered VBUS
* Top-level deck must define: IDAC (current into node DAC), the FB-to-NINV connection,
* and params VBUS, ISLED, CC, RB.

.model QMMBT2222A NPN(IS=1E-14 VAF=100 BF=200 IKF=0.3 XTB=1.5 BR=3 CJC=8E-12 CJE=25E-12
+ TR=100E-9 TF=400E-12 ITF=1 VTF=2 XTF=3 RB=10 RC=.3 RE=.2)
* JNJ-LTJR0106W15 fit to datasheet: VF 1.8 V @20 mA, 2.0 V @60 mA (typ). ISLED selects the VF corner.
.model LEDRED D(IS={ISLED} N=2 RS=3.58 CJO=50p)

* ---- DAC output and reconstruction filter (R = 220 ohm both ends, Butterworth fc ~7.0 MHz)
* Basic C0G 100 pF (C1546) both shunt legs; MS9708 output capacitance ~5 pF adds to CF1
RSRC DAC 0 220
CDACO DAC 0 5p
CF1 DAC 0 100p
* Basic 10 uH 0805 multilayer inductor (C1046): DCR 1.15R, Q 50 @ 2 MHz, SRF 24 MHz
LF1 DAC VINF 10u Rser=2.5 Cpar=4.4p
CF3 VINF 0 100p
RTERM VINF 0 220
* keep-alive offset: 3.3 V through 18k adds ~20 mV at VINF = ~2 mA per LED at DAC code 0,
* so the transistors never cut off and the op-amp never winds up (prevents step overshoot)
ROFF V3A VINF 18k

* ---- OPA2365 channel A, 3.3 V analog rail
V3A V3A 0 3.3
XUA VINF NINV V3A 0 OUTA OPA365
CC OUTA FB {CC}

* ---- four identical branches: base resistor, MMBT2222A, 10R emitter sense, 10R collector drop (12R is not a Basic part)
RB1 OUTA BAS1 {RB}
Q1 COL1 BAS1 EM1 QMMBT2222A
RE1 EM1 0 10
RF1 EM1 FB 1k
D1 VLEDA CAT1 LEDRED
RC1 CAT1 COL1 10

RB2 OUTA BAS2 {RB}
Q2 COL2 BAS2 EM2 QMMBT2222A
RE2 EM2 0 10
RF2 EM2 FB 1k
D2 VLEDA CAT2 LEDRED
RC2 CAT2 COL2 10

RB3 OUTA BAS3 {RB}
Q3 COL3 BAS3 EM3 QMMBT2222A
RE3 EM3 0 10
RF3 EM3 FB 1k
D3 VLEDA CAT3 LEDRED
RC3 CAT3 COL3 10

RB4 OUTA BAS4 {RB}
Q4 COL4 BAS4 EM4 QMMBT2222A
RE4 EM4 0 10
RF4 EM4 FB 1k
D4 VLEDA CAT4 LEDRED
RC4 CAT4 COL4 10

* ---- LED supply: VBUS -> ferrite bead -> 22 uF bulk + 1 uF local; VSENSE measures total LED current
VBUSS VBUSIN 0 {VBUS}
LFB VBUSIN VLED 1u Rser=0.05 Rpar=600
CBULK VLED 0 22u Rser=5m
CLOC VLED 0 1u Rser=10m
VSENSE VLED VLEDA 0
