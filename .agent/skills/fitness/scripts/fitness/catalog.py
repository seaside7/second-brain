"""Default data: muscle groups, exercise catalog, workout templates, baseline, targets.

Everything here is only the first-run seed. Once the database exists, templates,
exercises, targets and settings are edited through the service layer and the
database is the source of truth.
"""
from __future__ import annotations

# Muscle groups used for recovery tracking and the muscle-group summary.
# Delts are split so a Push day (front/side delts) and a Pull day (rear delts)
# on consecutive days do not trip the 48 h recovery rule.
MUSCLES: dict[str, str] = {
    'chest': 'Chest',
    'front_delts': 'Front Delts',
    'side_delts': 'Side Delts',
    'rear_delts': 'Rear Delts',
    'triceps': 'Triceps',
    'back': 'Back (Lats / Upper Back)',
    'biceps': 'Biceps',
    'quads': 'Quadriceps',
    'hamstrings': 'Hamstrings',
    'glutes': 'Glutes',
    'calves': 'Calves',
    'core': 'Core',
}

# How a recorded weight is meant (section 5 of the spec).
WEIGHT_MODES: dict[str, str] = {
    'barbell_total': 'Barbell - total incl. bar',
    'dumbbell_each': 'Dumbbell - per dumbbell',
    'plate_per_side': 'Plate-loaded - per side',
    'plate_total': 'Plate-loaded - total',
    'stack': 'Cable / machine - stack weight',
    'bodyweight_added': 'Bodyweight - added weight',
    'assisted': 'Assisted - assistance weight',
}

EQUIPMENT = ('barbell', 'dumbbell', 'cable', 'machine', 'plate_machine', 'bodyweight', 'assisted')

# name, equipment, weight_mode, compound, unilateral, increment_kg, primary, secondary
_E = [
    # Push
    ('Barbell Bench Press', 'barbell', 'barbell_total', 1, 0, 2.5, ['chest'], ['front_delts', 'triceps']),
    ('Incline Dumbbell Press', 'dumbbell', 'dumbbell_each', 1, 0, 2.0, ['chest'], ['front_delts', 'triceps']),
    ('Cable Chest Fly', 'cable', 'stack', 0, 0, 2.5, ['chest'], ['front_delts']),
    ('Dumbbell Shoulder Press', 'dumbbell', 'dumbbell_each', 1, 0, 2.0, ['front_delts'], ['side_delts', 'triceps']),
    ('Lateral Raise', 'dumbbell', 'dumbbell_each', 0, 0, 1.0, ['side_delts'], []),
    ('Triceps Rope Pushdown', 'cable', 'stack', 0, 0, 2.5, ['triceps'], []),
    # Pull
    ('Pull-up or Lat Pulldown', 'cable', 'stack', 1, 0, 2.5, ['back'], ['biceps', 'rear_delts']),
    ('Seated Cable Row', 'cable', 'stack', 1, 0, 2.5, ['back'], ['biceps', 'rear_delts']),
    ('Single-arm Dumbbell Row', 'dumbbell', 'dumbbell_each', 1, 1, 2.0, ['back'], ['biceps', 'rear_delts']),
    ('Face Pull', 'cable', 'stack', 0, 0, 2.5, ['rear_delts'], ['back']),
    ('Dumbbell Biceps Curl', 'dumbbell', 'dumbbell_each', 0, 0, 1.0, ['biceps'], []),
    ('Hammer Curl', 'dumbbell', 'dumbbell_each', 0, 0, 1.0, ['biceps'], []),
    # Legs
    ('Barbell Squat', 'barbell', 'barbell_total', 1, 0, 2.5, ['quads', 'glutes'], ['hamstrings', 'core']),
    ('Leg Press', 'plate_machine', 'plate_total', 1, 0, 5.0, ['quads'], ['glutes']),
    ('Bulgarian Split Squat', 'dumbbell', 'dumbbell_each', 1, 1, 2.0, ['quads', 'glutes'], ['hamstrings']),
    ('Leg Curl', 'machine', 'stack', 0, 0, 2.5, ['hamstrings'], []),
    ('Standing Calf Raise', 'machine', 'stack', 0, 0, 2.5, ['calves'], []),
    ('Cable Crunch', 'cable', 'stack', 0, 0, 2.5, ['core'], []),
    # Upper
    ('Incline Barbell Press', 'barbell', 'barbell_total', 1, 0, 2.5, ['chest'], ['front_delts', 'triceps']),
    ('Lat Pulldown', 'cable', 'stack', 1, 0, 2.5, ['back'], ['biceps', 'rear_delts']),
    ('Chest-supported Row', 'plate_machine', 'plate_per_side', 1, 0, 2.5, ['back'], ['rear_delts', 'biceps']),
    ('Single-arm Cable Chest Press', 'cable', 'stack', 1, 1, 2.5, ['chest'], ['front_delts', 'triceps']),
    ('Cable Lateral Raise', 'cable', 'stack', 0, 1, 2.5, ['side_delts'], []),
    ('Single-arm Biceps Curl', 'dumbbell', 'dumbbell_each', 0, 1, 1.0, ['biceps'], []),
    ('Single-arm Triceps Extension', 'cable', 'stack', 0, 1, 2.5, ['triceps'], []),
    # Lower
    ('Romanian Deadlift', 'barbell', 'barbell_total', 1, 0, 2.5, ['hamstrings', 'glutes'], ['back', 'core']),
    ('Hack Squat', 'plate_machine', 'plate_per_side', 1, 0, 2.5, ['quads'], ['glutes']),
    ('Single-leg Press', 'plate_machine', 'plate_total', 1, 1, 5.0, ['quads', 'glutes'], ['hamstrings']),
    ('Leg Extension', 'machine', 'stack', 0, 0, 2.5, ['quads'], []),
    ('Seated Leg Curl', 'machine', 'stack', 0, 0, 2.5, ['hamstrings'], []),
    ('Calf Raise', 'machine', 'stack', 0, 0, 2.5, ['calves'], []),
    ('Hanging Knee Raise', 'bodyweight', 'bodyweight_added', 0, 0, 1.0, ['core'], []),
    # Common substitutes (not in any template by default)
    ('Pull-up', 'bodyweight', 'bodyweight_added', 1, 0, 1.25, ['back'], ['biceps', 'rear_delts']),
    ('Assisted Pull-up', 'assisted', 'assisted', 1, 0, 2.5, ['back'], ['biceps', 'rear_delts']),
    ('Dumbbell Bench Press', 'dumbbell', 'dumbbell_each', 1, 0, 2.0, ['chest'], ['front_delts', 'triceps']),
    ('Machine Chest Press', 'machine', 'stack', 1, 0, 2.5, ['chest'], ['front_delts', 'triceps']),
    ('Smith Machine Squat', 'machine', 'plate_total', 1, 0, 5.0, ['quads', 'glutes'], ['hamstrings']),
    ('Goblet Squat', 'dumbbell', 'dumbbell_each', 1, 0, 2.0, ['quads', 'glutes'], ['core']),
    ('Lying Leg Curl', 'machine', 'stack', 0, 0, 2.5, ['hamstrings'], []),
    ('Seated Calf Raise', 'machine', 'stack', 0, 0, 2.5, ['calves'], []),
    ('Overhead Cable Triceps Extension', 'cable', 'stack', 0, 0, 2.5, ['triceps'], []),
    ('Cable Biceps Curl', 'cable', 'stack', 0, 0, 2.5, ['biceps'], []),
    ('Reverse Pec Deck', 'machine', 'stack', 0, 0, 2.5, ['rear_delts'], []),
    ('Plank', 'bodyweight', 'bodyweight_added', 0, 0, 1.0, ['core'], []),
]

EXERCISES: list[dict] = [
    {
        'name': n, 'equipment': eq, 'weight_mode': wm, 'is_compound': c,
        'is_unilateral': u, 'increment_kg': inc,
        'primary_muscles': prim, 'secondary_muscles': sec,
    }
    for (n, eq, wm, c, u, inc, prim, sec) in _E
]

# code, name, focus, [(exercise, sets, rep_min, rep_max)]
TEMPLATES: list[dict] = [
    {'code': 'push', 'name': 'Push', 'focus': 'Chest, Shoulders and Triceps', 'exercises': [
        ('Barbell Bench Press', 3, 5, 8),
        ('Incline Dumbbell Press', 3, 8, 12),
        ('Cable Chest Fly', 2, 12, 15),
        ('Dumbbell Shoulder Press', 3, 8, 12),
        ('Lateral Raise', 3, 12, 20),
        ('Triceps Rope Pushdown', 3, 10, 15),
    ]},
    {'code': 'pull', 'name': 'Pull', 'focus': 'Back and Biceps', 'exercises': [
        ('Pull-up or Lat Pulldown', 3, 6, 10),
        ('Seated Cable Row', 3, 8, 12),
        ('Single-arm Dumbbell Row', 3, 10, 12),
        ('Face Pull', 3, 12, 20),
        ('Dumbbell Biceps Curl', 3, 10, 12),
        ('Hammer Curl', 2, 10, 15),
    ]},
    {'code': 'legs', 'name': 'Legs', 'focus': 'Quadriceps, Hamstrings and Calves', 'exercises': [
        ('Barbell Squat', 3, 5, 8),
        ('Leg Press', 3, 8, 12),
        ('Bulgarian Split Squat', 2, 10, 12),
        ('Leg Curl', 3, 10, 15),
        ('Standing Calf Raise', 3, 12, 20),
        ('Cable Crunch', 3, 12, 15),
    ]},
    {'code': 'upper', 'name': 'Upper Body', 'focus': 'Hypertrophy', 'exercises': [
        ('Incline Barbell Press', 3, 6, 10),
        ('Lat Pulldown', 3, 8, 12),
        ('Chest-supported Row', 3, 8, 12),
        ('Single-arm Cable Chest Press', 2, 10, 15),
        ('Cable Lateral Raise', 3, 12, 20),
        ('Single-arm Biceps Curl', 2, 10, 15),
        ('Single-arm Triceps Extension', 2, 10, 15),
    ]},
    {'code': 'lower', 'name': 'Lower Body', 'focus': 'Glutes, Hamstrings and Core', 'exercises': [
        ('Romanian Deadlift', 3, 6, 10),
        ('Hack Squat', 3, 8, 12),
        ('Single-leg Press', 3, 10, 12),
        ('Leg Extension', 2, 12, 15),
        ('Seated Leg Curl', 3, 10, 15),
        ('Calf Raise', 3, 12, 20),
        ('Hanging Knee Raise', 3, 10, 15),
    ]},
]

ROTATION = ['push', 'pull', 'legs', 'upper', 'lower']

# Evolt 360 scan, 17 Nov 2026 (initial baseline).
BASELINE_SCAN = {
    'scan_date': '2026-11-17', 'scan_time': None, 'condition': 'unknown',
    'is_baseline': 1, 'source': 'evolt',
    'notes': 'Initial baseline (Evolt body composition analysis)',
    'weight_kg': 76.5, 'smm_kg': 37.4, 'lbm_kg': 66.8, 'bf_pct': 12.6,
    'fat_mass_kg': 9.7, 'visceral_level': 6, 'visceral_area_cm2': 57,
    'tbw_l': None, 'bio_age': 34, 'bwi': 8.7,
    'lean_left_arm': 4.71, 'lean_right_arm': 3.77,
    'lean_left_leg': 8.41, 'lean_right_leg': 9.0, 'lean_torso': 30.0,
}

# Scan metrics: key -> (label, unit, decimals, primary?)
SCAN_METRICS: dict[str, tuple] = {
    'weight_kg': ('Body Weight', 'kg', 1, True),
    'smm_kg': ('Skeletal Muscle Mass', 'kg', 1, True),
    'bf_pct': ('Body Fat Percentage', '%', 1, True),
    'fat_mass_kg': ('Total Fat Mass', 'kg', 1, True),
    'visceral_level': ('Visceral Fat Level', 'level', 0, True),
    'visceral_area_cm2': ('Visceral Fat Area', 'cm²', 0, True),
    'lbm_kg': ('Lean Body Mass', 'kg', 1, False),
    'tbw_l': ('Total Body Water', 'L', 1, False),
    'bio_age': ('Biological Age', 'years', 0, False),
    'bwi': ('BWI Score', 'score', 1, False),
    'lean_left_arm': ('Left Arm Lean Mass', 'kg', 2, False),
    'lean_right_arm': ('Right Arm Lean Mass', 'kg', 2, False),
    'lean_left_leg': ('Left Leg Lean Mass', 'kg', 2, False),
    'lean_right_leg': ('Right Leg Lean Mass', 'kg', 2, False),
    'lean_torso': ('Torso Lean Mass', 'kg', 2, False),
    'fat_left_arm': ('Left Arm Fat Mass', 'kg', 2, False),
    'fat_right_arm': ('Right Arm Fat Mass', 'kg', 2, False),
    'fat_left_leg': ('Left Leg Fat Mass', 'kg', 2, False),
    'fat_right_leg': ('Right Leg Fat Mass', 'kg', 2, False),
    'fat_torso': ('Torso Fat Mass', 'kg', 2, False),
}

# Change smaller than this between two scans is reported as "within normal
# measurement variation" (hydration, food, time of day) - never as real change.
NOISE_BAND = {
    'weight_kg': 1.0, 'smm_kg': 0.5, 'bf_pct': 1.0, 'fat_mass_kg': 0.7,
    'visceral_level': 1, 'visceral_area_cm2': 5, 'lbm_kg': 0.8,
}

SCAN_CONDITIONS = {
    'before_training': 'Before training',
    'after_training': 'After training',
    'rest_day': 'Rest day',
    'unknown': 'Not recorded',
}

DEFAULT_SETTINGS = {
    'targets': {
        'weight_kg': {'min': 79.0, 'max': 80.0},
        'smm_kg': {'min': 38.5, 'max': 39.5},
        'bf_pct': {'min': 12.0, 'max': 15.0},
        'visceral_level': {'min': None, 'max': 9},
        'notes': 'Improve muscle symmetry and lifting strength.',
    },
    'schedule': {
        'training_days': [0, 1, 2, 3, 4],     # Mon..Fri (Python weekday)
        'window_start': '11:00',
        'window_end': '13:00',
        'timezone': 'Asia/Jakarta',
        'recovery_hours': 48,
        'recovery_tolerance_hours': 4,       # 44 h still counts as recovered
        'partial_advance_ratio': 0.5,        # partial with >= 50% working sets advances rotation
    },
    'rotation': list(ROTATION),
    'rest_timer': {
        'compound': {'min': 120, 'max': 180, 'default': 150},
        'isolation': {'min': 60, 'max': 120, 'default': 90},
    },
    'module_start': None,                    # set on first sync (no backfill before this)
}

STATUSES = {
    'scheduled': 'Scheduled',
    'in_progress': 'In Progress',
    'completed': 'Completed',
    'partial': 'Partially Completed',
    'skipped': 'Skipped',
    'rest_day': 'Rest Day',
}
