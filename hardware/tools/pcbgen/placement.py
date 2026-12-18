"""Component placement for ofdm_vlc (board-relative mm, origin top-left, x right, y down; rotation CCW deg).

Floor plan (60 x 50 mm, 4 layers):
  left end    TX: 2x2 LED cluster (anodes in the middle band on a VLED pour), top channels drive upward,
              bottom channels downward, U5 LED-driver op-amp to the right of the cluster
  top-left    U3 DAC, rotated so D7..D0 face the MCU and the analog pins face the TX end;
              reconstruction filter between the DAC and the LEDs
  centre      U1 STM32H750 with its decoupling, Y1 HSE crystal at its left
  right       U4 ADC (data pins face the MCU), RX chain flowing upward from the photodiode to the ADC input
  bottom      J1 USB-C on the bottom edge, U2 USB3300 between J1 and the MCU, U7 (3V3A) left and U6 (3V3) right
"""

P = {}


def put(ref, x, y, r=0):
    P[ref] = (x, y, r)


# ---------------- mounting holes (M3, 3.5 mm from each corner)
put('H1', 3.5, 3.5); put('H2', 56.5, 3.5); put('H3', 3.5, 46.5); put('H4', 56.5, 46.5)

# ---------------- MCU (pin 1 top-left; left 1-25, bottom 26-50, right 51-75, top 76-100)
put('U1', 31.0, 22.0, 0)
put('C20', 21.7, 20.3, 90)          # VDD pin 11, tucked between Y1 and the pins
put('C28', 18.5, 14.2, 90)          # VBAT pin 6
put('C26', 21.25, 25.3, 180)        # VREF+ pin 20 (1u)
put('C27', 18.8, 25.7, 180)        # VDDA pin 21 (100n)
put('C21', 23.6, 31.3, 180)         # VDD pin 27
put('C22', 37.0, 31.8, 270)         # VDD pin 50
put('C18', 35.9, 32.9, 270)         # VCAP1 pin 48
put('C23', 40.75, 15.8, 0)          # VDD pin 75
put('C19', 40.75, 16.9, 0)          # VCAP2 pin 73
put('C24', 25.0, 12.25, 90)         # VDD pin 100
put('C25', 20.4, 14.3, 90)          # 4.7u bulk
put('Y1', 19.0, 22.0, 180)          # HSE_IN pad upper-right, HSE_OUT lower-left
put('C16', 19.4, 19.3, 180)           # HSE_IN load 18p
put('C17', 17.9, 24.7, 0)           # HSE_OUT load 18p
put('R6', 22.95, 12.25, 180)           # BOOT0 pull-down (pin 94)
put('R8', 19.4, 30.0, 0)            # HSYNC pull-down (pin 28)
put('R11', 19.4, 16.6, 0)          # DAC_CLK series (pin 39)
put('R12', 41.5, 24.0, 0)           # ADC_CLK series (pin 59)
put('R7', 41.5, 20.0, 0)            # MCO1 series (pin 67)

# ---------------- SWD header (top right)
put('J2', 46.0, 5.5, 0)
put('C29', 41.0, 11.2, 0)           # NRST

# ---------------- USB
put('U2', 30.25, 35.45, 90)          # data on top (D0..D7 left->right), controls right, DP/DM bottom
put('J1', 31.75, 47.5, 0)            # A6/A7 directly under U2 DP/DM; front overhangs the edge 1.15 mm
put('D6', 28.6, 40.45, 0)            # DNP ESD; bridges D- from B7 and taps D+, pads 1-6 / 3-4 joined under it
put('C8', 25.6, 33.45, 180)
put('C12', 25.6, 34.55, 180)
put('C14', 25.6, 35.85, 180)
put('C15', 22.8, 36.3, 180)
put('C9', 25.6, 36.95, 180)
put('R4', 24.9, 38.45, 0)
put('C13', 38.0, 34.6, 0)
put('C10', 34.0, 39.4, 0)
put('C11', 34.3, 33.45, 0)
put('R5', 20.2, 40.5, 0)
put('R1', 22.6, 41.05, 90)
put('R2', 20.0, 38.3, 0)
put('R3', 25.4, 42.6, 90)
put('C7', 25.4, 45.2, 90)

# ---------------- power
put('U6', 45.6, 46.2, 0)            # AMS1117 +3V3 (tab = output, on a pour)
put('C1', 44.2, 41.4, 0)           # VBUS bulk 10u
put('C2', 51.0, 44.3, 90)           # +3V3 22u
put('C3', 52.3, 44.3, 90)
put('U7', 12.8, 46.2, 180)          # AMS1117 +3.3VA
put('FB1', 22.4, 43.5, 0)
put('C4', 19.1, 43.5, 0)            # VBUS_A 10u
put('C5', 19.1, 45.6, 0)            # +3.3VA 22u
put('C6', 19.1, 47.2, 0)
put('TP1', 24.9, 47.6); put('TP2', 51.6, 48.4); put('TP3', 22.2, 48.6)

# ---------------- status LEDs (bottom-left)
put('D7', 30.4, 1.6, 0); put('R9', 30.4, 3.4, 0)
put('D8', 34.0, 1.6, 0); put('R10', 34.0, 3.4, 0)

# ---------------- DAC (r180: data pins on its right side, analog pins on its left side)
put('U3', 24.0, 6.1, 180)
put('C42', 18.6, 2.1, 180)            # REFIO
put('R20', 18.6, 3.5, 180)            # FS_ADJ 8.2k
put('C43', 18.6, 4.95, 180)           # COMP1 (to AVDD)
put('C44', 18.6, 7.0, 180)            # COMP2
put('C45', 18.6, 8.1, 180)            # AVDD 100n
put('C46', 18.6, 9.2, 180)            # AVDD 1u
put('C47', 18.6, 10.3, 180)           # DVDD
put('R21', 15.6, 5.2, 90)           # IOUTA load 220
put('R23', 15.6, 8.4, 90)           # IOUTB load 220
put('C40', 13.9, 5.2, 90)           # 100p
put('L1', 11.0, 3.0, 0)             # 10u
put('C41', 8.4, 5.4, 90)            # 100p
put('R22', 10.0, 5.6, 90)           # 220
put('R24', 11.6, 5.6, 90)           # 18k keep-alive
put('TP4', 14.0, 11.6)

# ---------------- LED driver
put('U5', 14.1, 25.3, 270)          # pins 1-4 on top: DRV, FB, IN+, GND
put('C48', 15.4, 20.3, 0)           # 22p comp, pins 1-2
put('C52', 16.0, 30.0, 0)           # supply
put('TP5', 14.6, 17.6)
# 2x2 cluster: top row r270 (cathode up), bottom row r90 (cathode down), anodes in the middle band
put('D1', 4.2, 22.4, 270); put('D2', 9.4, 22.4, 270)
put('D3', 4.2, 28.2, 90); put('D4', 9.4, 28.2, 90)
put('C49', 1.35, 25.3, 90)          # VLED 22u at the edge end of the anode band
put('C50', 6.8, 25.3, 90)           # VLED 1u between the columns
put('C51', 12.2, 31.6, 90)          # VLED 100n
put('FB2', 6.4, 42.1, 0)            # VBUS -> VLED
# top channels
put('R37', 4.2, 18.5, 90); put('R38', 9.4, 18.5, 90)            # collector 10R (pin 1 = cathode, bottom)
put('Q1', 4.2, 14.75, 270); put('Q2', 9.4, 14.75, 270)          # C down, E top-left, B top-right
put('R29', 2.6, 10.9, 90); put('R33', 4.2, 10.9, 90); put('R25', 5.8, 10.9, 90)
put('R30', 7.8, 10.9, 90); put('R34', 9.4, 10.9, 90); put('R26', 11.0, 10.9, 90)
# bottom channels (mirror)
put('R39', 4.2, 32.1, 270); put('R40', 9.4, 32.1, 270)
put('Q3', 4.2, 35.85, 90); put('Q4', 9.4, 35.85, 90)            # C up, B bottom-left, E bottom-right
put('R27', 2.6, 39.7, 270); put('R35', 4.2, 39.7, 270); put('R31', 5.8, 39.7, 270)
put('R28', 7.8, 39.7, 270); put('R36', 9.4, 39.7, 270); put('R32', 11.0, 39.7, 270)

# ---------------- ADC (r0: data pins on the left, analog/reference pins on the right)
put('U4', 48.0, 15.2, 0)
put('C76', 42.3, 12.4, 180)           # DRVDD (+3V3) pin 2
put('R67', 53.6, 20.0, 90)           # STBY pull-down pin 17
put('C83', 56.0, 9.9, 0); put('C84', 53.7, 9.9, 0)            # AVDD pin 28
put('R64', 56.3, 11.6, 180); put('C71', 53.7, 12.4, 270)          # anti-alias 51R + 330p into AIN (pin 27)
put('TP7', 58.6, 8.6)
put('C77', 58.7, 18.3, 90); put('C78', 53.7, 16.7, 0)         # VREF pins 18/26
put('C79', 56.0, 14.5, 0); put('C80', 56.0, 15.6, 0)           # REFTF / REFBF to GND
put('C81', 53.7, 14.4, 180); put('C82', 58.7, 15.2, 90)         # REFTF-REFBF
put('C72', 58.7, 21.4, 90); put('C73', 53.7, 15.6, 0)         # VMID 10u / 100n
put('R65', 56.0, 18.5, 90); put('R66', 55.9, 21.3, 0)         # VMID divider

# ---------------- RX analog chain (flows upward from the photodiode to the ADC input)
put('D5', 44.5, 35.5, 0)            # BPW34S: VPD pad left, TIA_IN pad right
put('U8', 53.2, 35.0, 0)            # A = TIA (left, facing the PD), B = gain 1 (right)
put('R51', 50.6, 31.4, 0)           # Rf 4.7k across pins 1-2
put('C62', 49.4, 30.0, 0); put('C63', 51.4, 30.0, 0)           # Cf: 10p + 22p in series
put('C64', 50.0, 39.2, 90); put('R52', 51.4, 39.6, 90); put('R53', 53.0, 39.6, 90)  # VREF_TIA
put('R54', 47.4, 31.8, 180); put('C65', 44.8, 31.8, 180)           # PD_DC RC
put('TP6', 44.2, 28.4)
put('C74', 55.8, 31.6, 0)           # U8 supply
put('C66', 55.2, 38.4, 0); put('R55', 55.5, 40.0, 0)           # gain-1 input coupling, bias to VMID
put('R56', 58.4, 34.8, 90); put('R60', 58.4, 37.9, 90); put('C67', 58.4, 41.0, 90)
put('U9', 53.2, 25.0, 0)            # A = gain 2 (left), B = gain 3 (right)
put('R57', 48.6, 24.0, 90); put('R61', 47.0, 24.0, 90); put('C68', 47.0, 27.1, 90)
put('R58', 58.4, 25.0, 90); put('R62', 58.4, 28.1, 90); put('C69', 58.4, 31.2, 90)
put('C75', 50.2, 21.4, 0)           # U9 supply
put('R50', 39.6, 37.4, 90); put('C60', 40.0, 40.9, 90); put('C61', 40.6, 32.4, 0)  # VPD bias + filter
