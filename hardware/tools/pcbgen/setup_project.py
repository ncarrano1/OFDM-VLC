"""Write net classes, design rules and the JLC04161H-7628 stackup into the KiCad project (system python).
Widths come from the JLCPCB impedance calculator for JLC04161H-7628 (L1 over L2, 7628 prepreg 0.2104 mm, er 4.4):
  50 ohm single-ended 14.12 mil = 0.359 mm;  90 ohm differential 11.44 mil / 8 mil gap = 0.291 / 0.203 mm."""
import json, os, re, sys

HW = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..'))
PRO = os.path.join(HW, 'ofdm_vlc.kicad_pro')
DRU = os.path.join(HW, 'ofdm_vlc.kicad_dru')


def nc(name, track, clr=0.15, via=0.5, drill=0.3, dpw=0.2, dpg=0.25, prio=0, color='rgba(0, 0, 0, 0.000)'):
    return {'bus_width': 12, 'clearance': clr, 'diff_pair_gap': dpg, 'diff_pair_via_gap': 0.25,
            'diff_pair_width': dpw, 'line_style': 0, 'microvia_diameter': 0.3, 'microvia_drill': 0.1,
            'name': name, 'pcb_color': color, 'priority': prio, 'schematic_color': 'rgba(0, 0, 0, 0.000)',
            'track_width': track, 'tuning_profile': '', 'via_diameter': via, 'via_drill': drill, 'wire_width': 6}


CLASSES = [
    nc('Default', 0.2, prio=2147483647),
    nc('GND', 0.4, via=0.6, prio=1),
    nc('Power', 0.4, clr=0.2, via=0.6, prio=2),            # +3V3, +3.3VA, PHY 1.8 V rails, VCAP
    nc('VBUS', 0.8, clr=0.2, via=0.6, prio=3),            # USB 5 V and the filtered 5 V branches
    nc('LED', 0.6, clr=0.2, via=0.6, prio=4),              # LED anodes/cathodes, collector and emitter nodes
    nc('USB90', 0.29, clr=0.2, dpw=0.29, dpg=0.2, prio=5),  # 90 ohm differential (JLC calculator)
    nc('ULPI50', 0.36, clr=0.15, prio=6),                  # 50 ohm single-ended (JLC calculator)
    nc('Clock', 0.25, clr=0.2, prio=7),                    # 10/24 MHz clocks: extra spacing
    nc('Analog', 0.25, clr=0.2, prio=8),                  # RX/TX small-signal analog
]

PATTERNS = [
    ('GND', 'GND'),
    ('Power', '+3V3'), ('Power', '+3.3VA'), ('Power', '/USB_PHY/PHY_*1V8'), ('Power', '/MCU/VCAP*'),
    ('VBUS', 'VBUS'), ('VBUS', '/Power/VBUS_A'),
    ('LED', '/TX_Chain/VLED'), ('LED', 'Net-(D[1-4]-K)'), ('LED', 'Net-(Q[1-4]-[CE])'),
    ('USB90', '/USB_PHY/USB_D[PM]'),
    ('ULPI50', '/MCU/ULPI_*'),
    ('Clock', '/MCU/DAC_CLK'), ('Clock', '/MCU/ADC_CLK'), ('Clock', '/MCU/MCO_24M'),
    ('Clock', 'Net-(U1-PE5)'), ('Clock', 'Net-(U1-PD12)'), ('Clock', 'Net-(U1-PA8)'),
    ('Clock', '/MCU/HSE_*'),
    ('Analog', '/RX_Chain/TIA_*'), ('Analog', '/RX_Chain/G*_OUT'), ('Analog', '/RX_Chain/VREF_TIA'),
    ('Analog', '/RX_Chain/VMID'), ('Analog', '/RX_Chain/ADC_*'), ('Analog', '/RX_Chain/VPD'),
    ('Analog', 'Net-(U4-AIN)'), ('Analog', 'Net-(U8*'), ('Analog', 'Net-(U9*'), ('Analog', 'Net-(C6[2-9]*'),
    ('Analog', 'Net-(R58*'), ('Analog', '/TX_Chain/DAC_*'), ('Analog', '/TX_Chain/LED_*'),
    ('Analog', 'Net-(U3-*'), ('Analog', 'Net-(U5*'), ('Analog', 'Net-(Q[1-4]-B)'),
]

RULES = {
    'min_clearance': 0.15, 'min_track_width': 0.15, 'min_via_diameter': 0.45, 'min_via_annular_width': 0.1,
    'min_through_hole_diameter': 0.3, 'min_hole_clearance': 0.25, 'min_hole_to_hole': 0.25,
    'min_copper_edge_clearance': 0.3, 'min_silk_clearance': 0.0, 'min_text_height': 0.8, 'min_text_thickness': 0.15,
    'min_microvia_diameter': 0.2, 'min_microvia_drill': 0.1, 'min_resolved_spokes': 1,
    'solder_mask_to_copper_clearance': 0.0, 'max_error': 0.005, 'min_groove_width': 0.0,
    'allow_blind_buried_vias': False, 'allow_microvias': False, 'use_height_for_length_calcs': True,
}

DRU_TEXT = r'''(version 1)
# ofdm_vlc custom design rules (JLCPCB 4-layer, JLC04161H-7628)

(rule "Solid pad connections (no thermal reliefs)"
    (constraint zone_connection solid))

(rule "Copper to board edge"
    (constraint edge_clearance (min 0.3mm)))

(rule "TIA input guard: other nets' tracks and vias stay 0.5 mm away"
    (condition "A.NetName == '/RX_Chain/TIA_IN' && B.NetName != '/RX_Chain/TIA_IN' && B.NetName != 'GND' && (B.Type == 'Track' || B.Type == 'Via')")
    (constraint clearance (min 0.5mm)))

(rule "Clock tracks keep 0.3 mm from other tracks"
    (condition "A.NetClass == 'Clock' && A.Type == 'Track' && B.Type == 'Track' && A.NetName != B.NetName")
    (constraint clearance (min 0.3mm)))

(rule "USB pair skew"
    (condition "A.NetClass == 'USB90'")
    (constraint skew (max 0.15mm)))

(rule "Pad neck-down for 0.5 mm pitch escapes"
    (condition "A.NetClass == 'ULPI50' || A.NetClass == 'USB90'")
    (constraint track_width (min 0.15mm)))
'''

STACKUP = '''		(stackup
			(layer "F.SilkS" (type "Top Silk Screen"))
			(layer "F.Paste" (type "Top Solder Paste"))
			(layer "F.Mask" (type "Top Solder Mask") (thickness 0.01))
			(layer "F.Cu" (type "copper") (thickness 0.035))
			(layer "dielectric 1" (type "prepreg") (thickness 0.2104) (material "7628 RC49%") (epsilon_r 4.4) (loss_tangent 0.02))
			(layer "In1.Cu" (type "copper") (thickness 0.0152))
			(layer "dielectric 2" (type "core") (thickness 1.065) (material "FR4") (epsilon_r 4.6) (loss_tangent 0.02))
			(layer "In2.Cu" (type "copper") (thickness 0.0152))
			(layer "dielectric 3" (type "prepreg") (thickness 0.2104) (material "7628 RC49%") (epsilon_r 4.4) (loss_tangent 0.02))
			(layer "B.Cu" (type "copper") (thickness 0.035))
			(layer "B.Mask" (type "Bottom Solder Mask") (thickness 0.01))
			(layer "B.Paste" (type "Bottom Solder Paste"))
			(layer "B.SilkS" (type "Bottom Silk Screen"))
			(copper_finish "HAL lead-free")
			(dielectric_constraints no)
		)
'''


def project():
    d = json.load(open(PRO))
    d['net_settings']['classes'] = CLASSES
    d['net_settings']['netclass_patterns'] = [{'netclass': c, 'pattern': p} for c, p in PATTERNS]
    d['board']['design_settings'] = {
        'meta': {'version': 2},
        'rules': RULES,
        'track_widths': [0.0, 0.2, 0.25, 0.29, 0.36, 0.4, 0.6, 0.8, 1.0],
        'via_dimensions': [{'diameter': 0.0, 'drill': 0.0}, {'diameter': 0.5, 'drill': 0.3},
                           {'diameter': 0.6, 'drill': 0.3}],
        'diff_pair_dimensions': [{'gap': 0.0, 'via_gap': 0.0, 'width': 0.0}, {'gap': 0.2, 'via_gap': 0.25, 'width': 0.29}],
        'defaults': {
            'board_outline_line_width': 0.1, 'copper_line_width': 0.2, 'copper_text_size_h': 1.5,
            'copper_text_size_v': 1.5, 'copper_text_thickness': 0.3, 'courtyard_line_width': 0.05,
            'fab_line_width': 0.1, 'fab_text_size_h': 0.8, 'fab_text_size_v': 0.8, 'fab_text_thickness': 0.12,
            'other_line_width': 0.1, 'silk_line_width': 0.15, 'silk_text_size_h': 0.8, 'silk_text_size_v': 0.8,
            'silk_text_thickness': 0.15, 'zones': {'min_clearance': 0.25},
            'pads': {'drill': 0.0, 'height': 1.5, 'width': 1.5},
        },
        'rule_severities': {'silk_overlap': 'warning', 'silk_edge_clearance': 'warning',
                            'lib_footprint_mismatch': 'ignore', 'lib_footprint_issues': 'ignore'},
    }
    json.dump(d, open(PRO, 'w'), indent=2)
    open(DRU, 'w').write(DRU_TEXT)


def stackup(pcb_path):
    s = open(pcb_path).read()
    if '(stackup' not in s:
        s = s.replace('\t(setup\n', '\t(setup\n' + STACKUP, 1)
        open(pcb_path, 'w').write(s)


if __name__ == '__main__':
    project()
    if len(sys.argv) > 1:
        stackup(sys.argv[1])
    print('project rules, net classes and stackup written')
