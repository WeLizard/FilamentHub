import { applyOrcaStructuredUiSetting } from '../utils/orcaPresetSettings';

export type OrcaStructuredFieldKind =
  | 'boolean'
  | 'enum'
  | 'integer'
  | 'float'
  | 'percent'
  | 'floatOrPercent'
  | 'string'
  | 'multiline'
  | 'stringList'
  | 'integerList'
  | 'floatList';

export type OrcaStructuredFieldTab =
  | 'quality'
  | 'strength'
  | 'speed'
  | 'support'
  | 'multimaterial'
  | 'others';

export interface OrcaStructuredFieldDef {
  key: string;
  kind: OrcaStructuredFieldKind;
  tab: OrcaStructuredFieldTab;
  section: string;
  min?: number;
  max?: number;
  step?: number | 'any';
  placeholder?: string;
  /** Parent values (one or any of several) under which Orca enables the option. */
  enabledWhen?: Record<string, string | readonly string[]>;
  /** Parent values under which Orca disables the option. */
  disabledWhen?: Record<string, string>;
  /** Older names OrcaSlicer renames to this key on load (PrintConfigDef::handle_legacy). */
  legacyKeys?: readonly string[];
  compact?: 'boolean' | 'select' | 'distance';
  validation?: 'distanceOrPercent' | 'filamentOrder';
  preserveEditedEmptyString?: boolean;
}

export const isOrcaStructuredFieldEnabled = (
  field: OrcaStructuredFieldDef,
  values: Record<string, string>,
): boolean =>
  // An unresolved inherited value is not evidence that the option is disabled.
  Object.entries(field.enabledWhen ?? {}).every(([key, expected]) => {
    const actual = values[key];
    return !actual || (typeof expected === 'string' ? actual === expected : expected.includes(actual));
  })
  && Object.entries(field.disabledWhen ?? {}).every(([key, blocked]) => values[key] !== blocked);

export const isOrcaStructuredFieldValueValid = (field: OrcaStructuredFieldDef, raw: string): boolean => {
  const value = raw.trim();
  if (!value) return true;
  if (field.validation === 'filamentOrder') return /^[1-9]\d*(\s*,\s*[1-9]\d*)*$/.test(value);
  if (field.validation === 'distanceOrPercent') {
    if (!/^(?:\d+(?:\.\d*)?|\.\d+)%?$/.test(value)) return false;
    const number = Number(value.replace(/%$/, ''));
    return Number.isFinite(number) && number >= (field.min ?? 0) && number <= (field.max ?? Infinity);
  }
  return true;
};

const splitLines = (value: string): string[] =>
  value
    .trim()
    .split('\n')
    .map((line) => line.trim())
    .filter((line) => line.length > 0);

const buildFieldDefs = (
  kind: OrcaStructuredFieldKind,
  tab: OrcaStructuredFieldTab,
  section: string,
  keysBlock: string,
): OrcaStructuredFieldDef[] => splitLines(keysBlock).map((key) => ({ key, kind, tab, section }));

const enumValues = (valuesBlock: string): string[] => splitLines(valuesBlock);

/** Patterns Orca can grade with adaptive density (is_adaptive_infill_pattern). */
const ADAPTIVE_INFILL_PATTERNS = ['gyroid', 'tpmsd', 'tpmsfk'] as const;

export const ORCA_STRUCTURED_TAB_ORDER: OrcaStructuredFieldTab[] = [
  'quality',
  'strength',
  'speed',
  'support',
  'multimaterial',
  'others',
];

export const ORCA_STRUCTURED_SECTION_ORDER: Record<OrcaStructuredFieldTab, string[]> = {
  quality: [
    'layerHeight',
    'lineWidth',
    'seam',
    'precision',
    'ironing',
    'zContouring',
    'wallGenerator',
    'wallsAndSurfaces',
    'bridging',
    'overhangs',
  ],
  strength: ['walls', 'topBottomShells', 'infill', 'advanced'],
  speed: ['initialLayerSpeed', 'otherLayersSpeed', 'overhangSpeed', 'travelSpeed', 'acceleration', 'jerk', 'advanced'],
  support: ['support', 'raft', 'supportFilament', 'supportIroning', 'advanced', 'treeSupports'],
  multimaterial: ['primeTower', 'featureFilaments', 'oozePrevention', 'flushOptions', 'advanced'],
  others: ['skirt', 'brim', 'specialMode', 'fuzzySkin', 'gcodeOutput', 'postProcessing', 'notes'],
};

export const ORCA_ADVANCED_FIELD_DEFS: OrcaStructuredFieldDef[] = [
  { key: 'enable_mixed_color_sublayer', kind: 'boolean', tab: 'quality', section: 'layerHeight' },
  { key: 'elefant_foot_layers_density', kind: 'percent', tab: 'quality', section: 'precision', min: 50, max: 100, step: 1, placeholder: '100' },
  { key: 'hole_to_polyhole_max_edges', kind: 'integer', tab: 'quality', section: 'precision', min: 3, step: 1, placeholder: '50' },
  { key: 'bridge_line_width', kind: 'floatOrPercent', tab: 'quality', section: 'bridging', min: 0, max: 100, placeholder: '100%' },
  { key: 'relative_bridge_angle', kind: 'boolean', tab: 'quality', section: 'bridging' },
  { key: 'ironing_expansion', kind: 'float', tab: 'quality', section: 'ironing', min: -100, max: 100, step: 0.01, placeholder: '0' },
  { key: 'zaa_enabled', kind: 'boolean', tab: 'quality', section: 'zContouring' },
  { key: 'zaa_minimize_perimeter_height', kind: 'float', tab: 'quality', section: 'zContouring', min: 0, max: 90, step: 0.1, placeholder: '35' },
  { key: 'zaa_min_z', kind: 'float', tab: 'quality', section: 'zContouring', min: 0, max: 100, step: 0.01, placeholder: '0.05' },
  { key: 'zaa_dont_alternate_fill_direction', kind: 'boolean', tab: 'quality', section: 'zContouring' },
  { key: 'wall_maximum_resolution', kind: 'float', tab: 'quality', section: 'wallGenerator', min: 0.005, max: 0.5, step: 0.005, placeholder: '0.5' },
  { key: 'wall_maximum_deviation', kind: 'float', tab: 'quality', section: 'wallGenerator', min: 0.005, max: 0.05, step: 0.005, placeholder: '0.025' },
  { key: 'top_surface_fill_order', kind: 'enum', tab: 'strength', section: 'topBottomShells' },
  { key: 'bottom_surface_fill_order', kind: 'enum', tab: 'strength', section: 'topBottomShells' },
  { key: 'top_layer_direction', kind: 'float', tab: 'strength', section: 'topBottomShells', min: -1, max: 360, step: 1, placeholder: '-1' },
  { key: 'bottom_layer_direction', kind: 'float', tab: 'strength', section: 'topBottomShells', min: -1, max: 360, step: 1, placeholder: '-1' },
  { key: 'center_of_surface_pattern', kind: 'enum', tab: 'strength', section: 'topBottomShells' },
  { key: 'top_surface_expansion', kind: 'float', tab: 'strength', section: 'topBottomShells', min: 0, step: 0.01, placeholder: '0' },
  { key: 'top_surface_expansion_margin', kind: 'float', tab: 'strength', section: 'topBottomShells', min: 0, max: 10, step: 0.01, placeholder: '0' },
  { key: 'top_surface_expansion_direction', kind: 'enum', tab: 'strength', section: 'topBottomShells' },
  { key: 'sparse_infill_smooth_factor', kind: 'percent', tab: 'strength', section: 'infill', min: 0, max: 100, step: 1, placeholder: '0' },
  { key: 'separated_infills', kind: 'boolean', tab: 'strength', section: 'infill' },
  { key: 'adaptive_infill_mode', kind: 'enum', tab: 'strength', section: 'infill', enabledWhen: { sparse_infill_pattern: ADAPTIVE_INFILL_PATTERNS }, legacyKeys: ['tpms_adaptive'], compact: 'select' },
  { key: 'adaptive_infill_interior_density', kind: 'percent', tab: 'strength', section: 'infill', min: 1, max: 100, step: 1, placeholder: '5', enabledWhen: { sparse_infill_pattern: ADAPTIVE_INFILL_PATTERNS }, disabledWhen: { adaptive_infill_mode: 'disabled' }, legacyKeys: ['tpms_interior_density'], compact: 'distance' },
  { key: 'adaptive_infill_gradient', kind: 'enum', tab: 'strength', section: 'infill', enabledWhen: { sparse_infill_pattern: ADAPTIVE_INFILL_PATTERNS }, disabledWhen: { adaptive_infill_mode: 'disabled' }, legacyKeys: ['tpms_adaptive_gradient'], compact: 'select' },
  { key: 'gyroid_optimized', kind: 'boolean', tab: 'strength', section: 'infill', enabledWhen: { sparse_infill_pattern: 'gyroid', adaptive_infill_mode: 'disabled' } },
  { key: 'lightning_overhang_angle', kind: 'float', tab: 'strength', section: 'infill', min: 5, max: 85, step: 1, placeholder: '45' },
  { key: 'lightning_prune_angle', kind: 'float', tab: 'strength', section: 'infill', min: 5, max: 85, step: 1, placeholder: '45' },
  { key: 'lightning_straightening_angle', kind: 'float', tab: 'strength', section: 'infill', min: 5, max: 85, step: 1, placeholder: '45' },
  { key: 'initial_layer_travel_jerk', kind: 'floatOrPercent', tab: 'speed', section: 'jerk', min: 0, placeholder: '100%' },
  { key: 'small_support_perimeter_speed', kind: 'floatOrPercent', tab: 'speed', section: 'otherLayersSpeed', placeholder: '50%' },
  { key: 'small_support_perimeter_threshold', kind: 'float', tab: 'speed', section: 'otherLayersSpeed', min: 0, step: 0.1, placeholder: '0' },
  { key: 'toolchange_ordering', kind: 'enum', tab: 'multimaterial', section: 'advanced' },
  { key: 'toolchange_cyclic_order', kind: 'string', tab: 'multimaterial', section: 'advanced', enabledWhen: { toolchange_ordering: 'cyclic' }, placeholder: '3,2,1,4', validation: 'filamentOrder', preserveEditedEmptyString: true },
  { key: 'toolchange_cyclic_first_layer', kind: 'boolean', tab: 'multimaterial', section: 'advanced', enabledWhen: { toolchange_ordering: 'cyclic' }, compact: 'boolean' },
  { key: 'brim_ears_outer_only', kind: 'boolean', tab: 'others', section: 'brim' },
  { key: 'brim_flow_ratio', kind: 'float', tab: 'others', section: 'brim', min: 0, max: 2, step: 0.01, placeholder: '1' },
  { key: 'combine_brims', kind: 'boolean', tab: 'others', section: 'brim' },
  { key: 'fuzzy_skin_ripples_per_layer', kind: 'integer', tab: 'others', section: 'fuzzySkin', min: 1, step: 1, placeholder: '15' },
  { key: 'fuzzy_skin_ripple_offset', kind: 'percent', tab: 'others', section: 'fuzzySkin', min: 0, max: 100, step: 1, placeholder: '50' },
  { key: 'fuzzy_skin_layers_between_ripple_offset', kind: 'integer', tab: 'others', section: 'fuzzySkin', min: 1, step: 1, placeholder: '1' },
  { key: 'process_change_extrusion_role_gcode', kind: 'multiline', tab: 'others', section: 'gcodeOutput' },
  ...buildFieldDefs(
    'boolean',
    'strength',
    'walls',
    `
alternate_extra_wall
detect_thin_wall
`,
  ),
  ...buildFieldDefs(
    'boolean',
    'quality',
    'overhangs',
    `
extra_perimeters_on_overhangs
detect_overhang_wall
`,
  ),
  { key: 'unsupported_wall_last', kind: 'boolean', tab: 'quality', section: 'overhangs', enabledWhen: { detect_overhang_wall: '1' }, compact: 'boolean' },
  ...buildFieldDefs('boolean', 'quality', 'overhangs', `
overhang_reverse
overhang_reverse_internal_only
make_overhang_printable
`,
  ),
  ...buildFieldDefs(
    'boolean',
    'quality',
    'seam',
    `
staggered_inner_seams
role_based_wipe_speed
wipe_on_loops
`,
  ),
  { key: 'wipe_inward', kind: 'boolean', tab: 'quality', section: 'seam', compact: 'boolean' },
  { key: 'wipe_inward_distance', kind: 'floatOrPercent', tab: 'quality', section: 'seam', enabledWhen: { wipe_inward: '1' }, compact: 'distance', min: 0, max: 100, placeholder: '50%', validation: 'distanceOrPercent' },
  ...buildFieldDefs('boolean', 'quality', 'seam', `
wipe_before_external_loop
seam_slope_conditional
seam_slope_entire_loop
seam_slope_inner_walls
`,
  ),
  ...buildFieldDefs(
    'boolean',
    'quality',
    'wallsAndSurfaces',
    `
reduce_crossing_wall
is_infill_first
only_one_wall_top
only_one_wall_first_layer
set_other_flow_ratios
small_area_infill_flow_compensation
`,
  ),
  ...buildFieldDefs(
    'boolean',
    'strength',
    'infill',
    `
symmetric_infill_y_axis
`,
  ),
  { key: 'infill_complete_top', kind: 'boolean', tab: 'strength', section: 'infill', enabledWhen: { sparse_infill_pattern: '3dhoneycomb' } },
  ...buildFieldDefs(
    'boolean',
    'strength',
    'advanced',
    `
align_infill_direction_to_model
infill_combination
detect_narrow_internal_solid_infill
`,
  ),
  ...buildFieldDefs(
    'boolean',
    'quality',
    'ironing',
    `
ironing_angle_fixed
`,
  ),
  ...buildFieldDefs(
    'boolean',
    'support',
    'supportIroning',
    `
support_ironing
`,
  ),
  ...buildFieldDefs(
    'boolean',
    'support',
    'advanced',
    `
independent_support_layer_height
support_interface_loop_pattern
bridge_no_support
`,
  ),
  ...buildFieldDefs(
    'boolean',
    'support',
    'support',
    `
support_on_build_plate_only
support_critical_regions_only
support_remove_small_overhang
`,
  ),
  ...buildFieldDefs(
    'boolean',
    'support',
    'supportFilament',
    `
support_interface_not_for_body
`,
  ),
  ...buildFieldDefs(
    'boolean',
    'support',
    'treeSupports',
    `
tree_support_auto_brim
`,
  ),
  ...buildFieldDefs(
    'boolean',
    'quality',
    'bridging',
    `
thick_bridges
thick_internal_bridges
`,
  ),
  ...buildFieldDefs(
    'boolean',
    'speed',
    'advanced',
    `
extrusion_rate_smoothing_external_perimeter_only
`,
  ),
  ...buildFieldDefs(
    'boolean',
    'speed',
    'overhangSpeed',
    `
enable_overhang_speed
slowdown_for_curled_perimeters
`,
  ),
  ...buildFieldDefs(
    'boolean',
    'speed',
    'acceleration',
    `
accel_to_decel_enable
`,
  ),
  ...buildFieldDefs(
    'boolean',
    'multimaterial',
    'primeTower',
    `
enable_prime_tower
prime_tower_enable_framework
prime_tower_skip_points
prime_tower_flat_ironing
enable_tower_interface_features
enable_tower_interface_cooldown_during_tower
wipe_tower_no_sparse_layers
`,
  ),
  { key: 'wipe_tower_sparse_layers_combination', kind: 'boolean', tab: 'multimaterial', section: 'primeTower', enabledWhen: { enable_prime_tower: '1', wipe_tower_no_sparse_layers: '0' }, compact: 'boolean' },
  ...buildFieldDefs('boolean', 'multimaterial', 'primeTower', `
wipe_tower_fillet_wall
single_extruder_multi_material_priming
`,
  ),
  ...buildFieldDefs(
    'boolean',
    'multimaterial',
    'oozePrevention',
    `
ooze_prevention
`,
  ),
  ...buildFieldDefs(
    'boolean',
    'multimaterial',
    'flushOptions',
    `
flush_into_infill
flush_into_objects
flush_into_support
`,
  ),
  ...buildFieldDefs(
    'boolean',
    'multimaterial',
    'advanced',
    `
interface_shells
interlocking_beam
`,
  ),
  ...buildFieldDefs(
    'boolean',
    'quality',
    'precision',
    `
precise_z_height
precise_outer_wall
hole_to_polyhole
hole_to_polyhole_twisted
`,
  ),
  ...buildFieldDefs(
    'boolean',
    'quality',
    'layerHeight',
    `
adaptive_layer_height
`,
  ),
  ...buildFieldDefs(
    'boolean',
    'others',
    'skirt',
    `
single_loop_draft_shield
`,
  ),
  ...buildFieldDefs(
    'boolean',
    'others',
    'brim',
    `
brim_use_efc_outline
`,
  ),
  ...buildFieldDefs(
    'boolean',
    'others',
    'specialMode',
    `
spiral_mode_smooth
enable_wrapping_detection
calib_flowrate_topinfill_special_order
`,
  ),
  ...buildFieldDefs(
    'boolean',
    'others',
    'fuzzySkin',
    `
fuzzy_skin_first_layer
`,
  ),
  ...buildFieldDefs(
    'boolean',
    'others',
    'gcodeOutput',
    `
reduce_infill_retraction
gcode_add_line_number
gcode_comments
`,
  ),
  { key: 'high_precision_gcode', kind: 'boolean', tab: 'others', section: 'gcodeOutput' },
  ...buildFieldDefs('boolean', 'others', 'gcodeOutput', `
gcode_label_objects
exclude_object
`,
  ),
  { key: 'exclude_object_tolerance', kind: 'float', tab: 'others', section: 'gcodeOutput', min: 0, max: 5, step: 0.01, placeholder: '0.1', enabledWhen: { exclude_object: '1' }, compact: 'distance' },
  ...buildFieldDefs(
    'enum',
    'others',
    'specialMode',
    `
slicing_mode
print_sequence
print_order
timelapse_type
`,
  ),
  ...buildFieldDefs(
    'enum',
    'strength',
    'advanced',
    `
ensure_vertical_shell_thickness
`,
  ),
  ...buildFieldDefs(
    'enum',
    'quality',
    'wallsAndSurfaces',
    `
wall_direction
wall_sequence
`,
  ),
  ...buildFieldDefs(
    'enum',
    'strength',
    'topBottomShells',
    `
top_surface_pattern
bottom_surface_pattern
`,
  ),
  ...buildFieldDefs(
    'enum',
    'quality',
    'bridging',
    `
counterbore_hole_bridging
dont_filter_internal_bridges
enable_extra_bridge_layer
`,
  ),
  ...buildFieldDefs(
    'enum',
    'strength',
    'infill',
    `
internal_solid_infill_pattern
gap_fill_target
`,
  ),
  ...buildFieldDefs(
    'enum',
    'quality',
    'ironing',
    `
ironing_pattern
`,
  ),
  ...buildFieldDefs(
    'enum',
    'support',
    'supportIroning',
    `
support_ironing_pattern
`,
  ),
  ...buildFieldDefs(
    'enum',
    'others',
    'fuzzySkin',
    `
fuzzy_skin
fuzzy_skin_noise_type
fuzzy_skin_mode
`,
  ),
  ...buildFieldDefs(
    'enum',
    'others',
    'skirt',
    `
skirt_type
draft_shield
`,
  ),
  ...buildFieldDefs(
    'enum',
    'others',
    'brim',
    `
brim_type
`,
  ),
  ...buildFieldDefs(
    'enum',
    'support',
    'support',
    `
support_style
`,
  ),
  ...buildFieldDefs(
    'enum',
    'support',
    'advanced',
    `
support_base_pattern
support_interface_pattern
`,
  ),
  ...buildFieldDefs(
    'enum',
    'quality',
    'wallGenerator',
    `
wall_generator
`,
  ),
  ...buildFieldDefs(
    'enum',
    'multimaterial',
    'primeTower',
    `
wipe_tower_wall_type
`,
  ),
  ...buildFieldDefs(
    'enum',
    'quality',
    'seam',
    `
seam_slope_type
`,
  ),
  ...buildFieldDefs(
    'integer',
    'strength',
    'infill',
    `
fill_multiline
`,
  ),
  ...buildFieldDefs(
    'integer',
    'others',
    'fuzzySkin',
    `
fuzzy_skin_octaves
`,
  ),
  ...buildFieldDefs(
    'integer',
    'others',
    'skirt',
    `
skirt_height
`,
  ),
  ...buildFieldDefs(
    'integer',
    'support',
    'support',
    `
enforce_support_layers
`,
  ),
  ...buildFieldDefs(
    'integer',
    'support',
    'advanced',
    `
support_interface_top_layers
support_interface_bottom_layers
tree_support_wall_count
`,
  ),
  ...buildFieldDefs(
    'integer',
    'support',
    'supportFilament',
    `
support_filament
support_interface_filament
`,
  ),
  ...buildFieldDefs(
    'integer',
    'multimaterial',
    'featureFilaments',
    `
wall_filament
sparse_infill_filament
solid_infill_filament
wipe_tower_filament
`,
  ),
  ...buildFieldDefs(
    'integer',
    'multimaterial',
    'oozePrevention',
    `
standby_temperature_delta
preheat_steps
`,
  ),
  ...buildFieldDefs(
    'integer',
    'quality',
    'precision',
    `
elefant_foot_compensation_layers
`,
  ),
  ...buildFieldDefs(
    'integer',
    'quality',
    'wallGenerator',
    `
wall_distribution_count
`,
  ),
  ...buildFieldDefs(
    'integer',
    'speed',
    'initialLayerSpeed',
    `
slow_down_layers
`,
  ),
  ...buildFieldDefs(
    'integer',
    'quality',
    'seam',
    `
scarf_angle_threshold
seam_slope_steps
`,
  ),
  ...buildFieldDefs(
    'integer',
    'multimaterial',
    'advanced',
    `
interlocking_beam_layer_count
interlocking_depth
interlocking_boundary_avoidance
`,
  ),
  ...buildFieldDefs(
    'float',
    'quality',
    'precision',
    `
slice_closing_radius
elefant_foot_compensation
xy_contour_compensation
xy_hole_compensation
resolution
`,
  ),
  ...buildFieldDefs(
    'float',
    'others',
    'specialMode',
    `
spiral_starting_flow_ratio
spiral_finishing_flow_ratio
`,
  ),
  ...buildFieldDefs(
    'float',
    'strength',
    'topBottomShells',
    `
top_shell_thickness
bottom_shell_thickness
`,
  ),
  ...buildFieldDefs(
    'float',
    'strength',
    'infill',
    `
lateral_lattice_angle_1
lateral_lattice_angle_2
infill_overhang_angle
infill_direction
solid_infill_direction
infill_shift_step
infill_lock_depth
skin_infill_depth
filter_out_gap_fill
`,
  ),
  ...buildFieldDefs(
    'float',
    'strength',
    'advanced',
    `
minimum_sparse_infill_area
bridge_angle
internal_bridge_angle
`,
  ),
  ...buildFieldDefs(
    'float',
    'speed',
    'otherLayersSpeed',
    `
ironing_speed
top_surface_speed
support_speed
support_interface_speed
gap_infill_speed
small_perimeter_threshold
`,
  ),
  ...buildFieldDefs(
    'float',
    'support',
    'supportIroning',
    `
support_ironing_spacing
`,
  ),
  ...buildFieldDefs(
    'float',
    'others',
    'fuzzySkin',
    `
fuzzy_skin_thickness
fuzzy_skin_point_distance
fuzzy_skin_scale
fuzzy_skin_persistence
`,
  ),
  ...buildFieldDefs(
    'float',
    'speed',
    'advanced',
    `
max_volumetric_extrusion_rate_slope
max_volumetric_extrusion_rate_slope_segment_length
`,
  ),
  ...buildFieldDefs(
    'float',
    'support',
    'advanced',
    `
support_object_xy_distance
support_object_first_layer_gap
support_base_pattern_spacing
support_expansion
support_angle
support_interface_spacing
support_top_z_distance
max_bridge_length
support_bottom_z_distance
support_bottom_interface_spacing
`,
  ),
  ...buildFieldDefs(
    'float',
    'speed',
    'travelSpeed',
    `
travel_speed_z
`,
  ),
  ...buildFieldDefs(
    'float',
    'speed',
    'acceleration',
    `
outer_wall_acceleration
initial_layer_acceleration
top_surface_acceleration
inner_wall_acceleration
`,
  ),
  ...buildFieldDefs(
    'float',
    'others',
    'skirt',
    `
skirt_speed
min_skirt_length
skirt_distance
skirt_start_angle
`,
  ),
  ...buildFieldDefs(
    'float',
    'others',
    'brim',
    `
brim_object_gap
brim_ears_max_angle
brim_ears_detection_length
`,
  ),
  ...buildFieldDefs(
    'float',
    'support',
    'support',
    `
raft_first_layer_expansion
`,
  ),
  ...buildFieldDefs(
    'float',
    'support',
    'raft',
    `
raft_contact_distance
raft_expansion
`,
  ),
  ...buildFieldDefs(
    'float',
    'multimaterial',
    'oozePrevention',
    `
preheat_time
`,
  ),
  ...buildFieldDefs(
    'float',
    'quality',
    'bridging',
    `
bridge_flow
internal_bridge_flow
`,
  ),
  ...buildFieldDefs(
    'float',
    'multimaterial',
    'primeTower',
    `
prime_tower_width
prime_tower_brim_width
prime_volume
wipe_tower_cone_angle
wipe_tower_max_purge_speed
wipe_tower_extra_rib_length
wipe_tower_rib_width
wipe_tower_bridging
wipe_tower_rotation_angle
`,
  ),
  ...buildFieldDefs(
    'float',
    'support',
    'treeSupports',
    `
tree_support_branch_angle
tree_support_angle_slow
tree_support_branch_distance
tree_support_tip_diameter
tree_support_branch_diameter
tree_support_branch_diameter_angle
tree_support_brim_width
tree_support_branch_distance_organic
tree_support_branch_diameter_organic
tree_support_branch_angle_organic
`,
  ),
  ...buildFieldDefs(
    'float',
    'quality',
    'wallGenerator',
    `
wall_transition_angle
min_length_factor
`,
  ),
  ...buildFieldDefs(
    'float',
    'speed',
    'jerk',
    `
default_jerk
outer_wall_jerk
inner_wall_jerk
infill_jerk
top_surface_jerk
initial_layer_jerk
travel_jerk
default_junction_deviation
`,
  ),
  ...buildFieldDefs(
    'float',
    'quality',
    'wallsAndSurfaces',
    `
top_solid_infill_flow_ratio
bottom_solid_infill_flow_ratio
print_flow_ratio
first_layer_flow_ratio
outer_wall_flow_ratio
inner_wall_flow_ratio
overhang_flow_ratio
sparse_infill_flow_ratio
internal_solid_infill_flow_ratio
gap_fill_flow_ratio
support_flow_ratio
support_interface_flow_ratio
`,
  ),
  ...buildFieldDefs(
    'float',
    'quality',
    'overhangs',
    `
make_overhang_printable_angle
make_overhang_printable_hole_size
`,
  ),
  ...buildFieldDefs(
    'float',
    'multimaterial',
    'advanced',
    `
mmu_segmented_region_max_width
mmu_segmented_region_interlocking_depth
interlocking_orientation
interlocking_beam_width
`,
  ),
  ...buildFieldDefs(
    'float',
    'quality',
    'seam',
    `
scarf_joint_flow_ratio
seam_slope_min_length
`,
  ),
  ...buildFieldDefs(
    'percent',
    'strength',
    'topBottomShells',
    `
top_surface_density
bottom_surface_density
top_bottom_infill_wall_overlap
`,
  ),
  ...buildFieldDefs(
    'percent',
    'strength',
    'infill',
    `
skeleton_infill_density
skin_infill_density
infill_wall_overlap
`,
  ),
  ...buildFieldDefs(
    'percent',
    'quality',
    'ironing',
    `
ironing_flow
`,
  ),
  ...buildFieldDefs(
    'percent',
    'support',
    'supportIroning',
    `
support_ironing_flow
`,
  ),
  ...buildFieldDefs(
    'percent',
    'support',
    'support',
    `
raft_first_layer_density
`,
  ),
  ...buildFieldDefs(
    'percent',
    'multimaterial',
    'primeTower',
    `
prime_tower_infill_gap
wipe_tower_extra_spacing
wipe_tower_extra_flow
`,
  ),
  ...buildFieldDefs(
    'percent',
    'support',
    'treeSupports',
    `
tree_support_top_rate
`,
  ),
  ...buildFieldDefs(
    'percent',
    'quality',
    'wallGenerator',
    `
wall_transition_length
wall_transition_filter_deviation
min_feature_size
min_bead_width
initial_layer_min_bead_width
`,
  ),
  ...buildFieldDefs(
    'percent',
    'speed',
    'acceleration',
    `
accel_to_decel_factor
`,
  ),
  ...buildFieldDefs(
    'percent',
    'quality',
    'bridging',
    `
bridge_density
internal_bridge_density
`,
  ),
  ...buildFieldDefs(
    'percent',
    'quality',
    'seam',
    `
scarf_overhang_threshold
`,
  ),
  ...buildFieldDefs(
    'floatOrPercent',
    'others',
    'specialMode',
    `
spiral_mode_max_xy_smoothing
`,
  ),
  ...buildFieldDefs(
    'floatOrPercent',
    'quality',
    'overhangs',
    `
overhang_reverse_threshold
`,
  ),
  ...buildFieldDefs(
    'floatOrPercent',
    'quality',
    'wallsAndSurfaces',
    `
max_travel_detour_distance
min_width_top_surface
`,
  ),
  ...buildFieldDefs(
    'floatOrPercent',
    'speed',
    'overhangSpeed',
    `
internal_bridge_speed
overhang_1_4_speed
overhang_2_4_speed
overhang_3_4_speed
overhang_4_4_speed
`,
  ),
  ...buildFieldDefs(
    'floatOrPercent',
    'support',
    'support',
    `
support_threshold_overlap
`,
  ),
  ...buildFieldDefs(
    'floatOrPercent',
    'quality',
    'lineWidth',
    `
line_width
initial_layer_line_width
inner_wall_line_width
outer_wall_line_width
sparse_infill_line_width
internal_solid_infill_line_width
skin_infill_line_width
skeleton_infill_line_width
top_surface_line_width
support_line_width
`,
  ),
  ...buildFieldDefs(
    'floatOrPercent',
    'strength',
    'advanced',
    `
infill_combination_max_layer_height
`,
  ),
  ...buildFieldDefs(
    'floatOrPercent',
    'speed',
    'otherLayersSpeed',
    `
small_perimeter_speed
`,
  ),
  ...buildFieldDefs(
    'floatOrPercent',
    'quality',
    'seam',
    `
seam_gap
wipe_speed
scarf_joint_speed
seam_slope_start_height
`,
  ),
  ...buildFieldDefs(
    'floatOrPercent',
    'speed',
    'acceleration',
    `
bridge_acceleration
sparse_infill_acceleration
internal_solid_infill_acceleration
`,
  ),
  ...buildFieldDefs(
    'floatOrPercent',
    'speed',
    'initialLayerSpeed',
    `
initial_layer_travel_speed
`,
  ),
  ...buildFieldDefs(
    'floatOrPercent',
    'strength',
    'infill',
    `
infill_anchor
infill_anchor_max
`,
  ),
  ...buildFieldDefs(
    'floatOrPercent',
    'quality',
    'precision',
    `
hole_to_polyhole_threshold
`,
  ),
  ...buildFieldDefs(
    'string',
    'strength',
    'infill',
    `
sparse_infill_rotate_template
solid_infill_rotate_template
`,
  ),
  ...buildFieldDefs(
    'string',
    'strength',
    'advanced',
    `
extra_solid_infills
`,
  ),
  ...buildFieldDefs(
    'string',
    'others',
    'gcodeOutput',
    `
filename_format
`,
  ),
  ...buildFieldDefs(
    'stringList',
    'others',
    'specialMode',
    `
print_extruder_variant
`,
  ),
  ...buildFieldDefs(
    'stringList',
    'others',
    'postProcessing',
    `
post_process
`,
  ),
  ...buildFieldDefs(
    'stringList',
    'quality',
    'wallsAndSurfaces',
    `
small_area_infill_flow_compensation_model
`,
  ),
  ...buildFieldDefs(
    'integerList',
    'multimaterial',
    'featureFilaments',
    `
print_extruder_id
`,
  ),
  ...buildFieldDefs(
    'floatList',
    'multimaterial',
    'flushOptions',
    `
wiping_volumes_extruders
`,
  ),
];

export const ORCA_ADVANCED_FIELD_KEYS = new Set(ORCA_ADVANCED_FIELD_DEFS.map((field) => field.key));

export interface OrcaLabel {
  en: string;
  ru: string;
  /** Simplified Chinese, worded after OrcaSlicer's own zh_CN translation. */
  zh: string;
}

/** Picks the label text for an interface language code (ru*, zh*, anything else is English). */
export const pickOrcaLabel = (label: OrcaLabel | undefined, language: string | undefined): string | undefined => {
  if (!label) return undefined;
  const code = (language ?? '').toLowerCase();
  if (code.startsWith('ru')) return label.ru || label.en;
  if (code.startsWith('zh')) return label.zh || label.en;
  return label.en;
};

export const ORCA_ADVANCED_FIELD_LABELS: Record<string, OrcaLabel> = {
  unsupported_wall_last: { en: "Print unsupported walls last", ru: "Неподдерживаемые стенки в конце", zh: "最后打印无支撑墙" },
  wipe_inward: { en: "Wipe inward", ru: "Очистка внутрь", zh: "向内擦拭" },
  wipe_inward_distance: { en: "Wipe inward distance (mm or %)", ru: "Смещение очистки внутрь (мм или %)", zh: "向内擦拭距离（mm 或 %）" },
  wipe_tower_sparse_layers_combination: { en: "Combine sparse prime tower layers", ru: "Объединять разреженные слои башни", zh: "合并擦拭塔稀疏层" },
  toolchange_cyclic_order: { en: "Cyclic filament order", ru: "Циклический порядок филаментов", zh: "循环耗材顺序" },
  toolchange_cyclic_first_layer: { en: "Apply cyclic order to first layer", ru: "Циклический порядок на первом слое", zh: "首层应用循环顺序" },
  bottom_layer_direction: { en: 'Bottom layer direction', ru: 'Направление нижнего слоя', zh: '底层方向' },
  bottom_surface_fill_order: { en: 'Bottom surface fill order', ru: 'Порядок заполнения нижней поверхности', zh: '底面填充顺序' },
  bridge_line_width: { en: 'Bridge line width', ru: 'Ширина линии моста', zh: '桥接线宽' },
  brim_flow_ratio: { en: 'Brim flow ratio', ru: 'Коэффициент потока каймы', zh: 'Brim流量比' },
  center_of_surface_pattern: { en: 'Center surface pattern on', ru: 'Центрировать рисунок поверхности по', zh: '表面图案居中于' },
  combine_brims: { en: 'Combine brims', ru: 'Объединять близкие каймы', zh: '合并Brim' },
  elefant_foot_layers_density: { en: 'Elephant foot layers density', ru: 'Плотность слоёв компенсации слоновьей ноги', zh: '象脚补偿层密度' },
  enable_mixed_color_sublayer: { en: 'Mixed color sublayer', ru: 'Подслои смешивания цветов', zh: '混色子层' },
  fuzzy_skin_layers_between_ripple_offset: { en: 'Layers between ripple offset', ru: 'Слоёв между смещениями ряби', zh: '波纹偏移之间的层数' },
  fuzzy_skin_ripple_offset: { en: 'Ripple offset', ru: 'Смещение ряби', zh: '波纹偏移' },
  fuzzy_skin_ripples_per_layer: { en: 'Ripples per layer', ru: 'Волн на слой', zh: '每层波纹数' },
  gyroid_optimized: { en: 'Gyroid Z-buckling optimization', ru: 'Оптимизация гироида против изгиба по Z', zh: '螺旋体 Z 向屈曲优化' },
  adaptive_infill_mode: { en: 'Adaptive density', ru: 'Адаптивная плотность', zh: '自适应密度' },
  adaptive_infill_interior_density: { en: 'Interior density', ru: 'Внутренняя плотность', zh: '内部密度' },
  adaptive_infill_gradient: { en: 'Adaptive gradient', ru: 'Адаптивный градиент', zh: '自适应渐变' },
  infill_complete_top: { en: 'Fill pattern tops', ru: 'Заполнять верх шаблона', zh: '顶面填充图案' },
  high_precision_gcode: { en: 'High precision G-code', ru: 'Повышенная точность координат', zh: '高精度 G-code' },
  exclude_object_tolerance: { en: 'Outline tolerance', ru: 'Допуск контура объекта', zh: '轮廓容差' },
  hole_to_polyhole_max_edges: { en: 'Maximum polyhole edge count', ru: 'Максимум граней полигонального отверстия', zh: '多边形孔最大边数' },
  initial_layer_travel_jerk: { en: 'First layer travel jerk', ru: 'Рывок перемещений первого слоя', zh: '首层空驶抖动' },
  ironing_expansion: { en: 'Ironing expansion', ru: 'Расширение области разглаживания', zh: '熨烫扩展' },
  lightning_overhang_angle: { en: 'Lightning overhang angle', ru: 'Угол нависания Lightning', zh: '闪电悬垂角度' },
  lightning_prune_angle: { en: 'Lightning prune angle', ru: 'Угол отсечения ветвей Lightning', zh: '闪电修剪角度' },
  lightning_straightening_angle: { en: 'Lightning straightening angle', ru: 'Угол выпрямления Lightning', zh: '闪电拉直角度' },
  process_change_extrusion_role_gcode: { en: 'Change extrusion role G-code', ru: 'G-code при смене роли экструзии', zh: '挤出类型更换G-code' },
  relative_bridge_angle: { en: 'Relative bridge angle', ru: 'Относительный угол моста', zh: '相对桥接角度' },
  brim_ears_outer_only: { en: 'Brim ears outer corners only', ru: 'Ушки каймы только на внешних углах', zh: '圆盘仅用于外角' },
  separated_infills: { en: 'Separated infills', ru: 'Раздельное заполнение', zh: '分离式填充' },
  small_support_perimeter_speed: { en: 'Small support perimeters', ru: 'Малые периметры поддержек', zh: '支撑微小部位' },
  small_support_perimeter_threshold: { en: 'Small support perimeters threshold', ru: 'Порог малых периметров поддержек', zh: '支撑微小部位阈值' },
  sparse_infill_smooth_factor: { en: 'Sparse infill smooth factor', ru: 'Сглаживание разреженного заполнения', zh: '稀疏填充平滑系数' },
  toolchange_ordering: { en: 'Toolchange ordering', ru: 'Порядок смены инструмента', zh: '换料顺序' },
  top_layer_direction: { en: 'Top layer direction', ru: 'Направление верхнего слоя', zh: '顶层方向' },
  top_surface_expansion: { en: 'Top surface expansion', ru: 'Расширение верхней поверхности', zh: '顶面扩展' },
  top_surface_expansion_direction: { en: 'Top expansion direction', ru: 'Направление расширения верхней поверхности', zh: '顶面扩展方向' },
  top_surface_expansion_margin: { en: 'Top surface expansion margin', ru: 'Граница расширения верхней поверхности', zh: '顶面扩展边距' },
  top_surface_fill_order: { en: 'Top surface fill order', ru: 'Порядок заполнения верхней поверхности', zh: '顶面填充顺序' },
  wall_maximum_deviation: { en: 'Maximum wall deviation', ru: 'Максимальное отклонение стенки', zh: '最大墙体偏差' },
  wall_maximum_resolution: { en: 'Maximum wall resolution', ru: 'Максимальное разрешение стенки', zh: '最大墙体分辨率' },
  zaa_dont_alternate_fill_direction: { en: "Don't alternate fill direction", ru: 'Не чередовать направление заполнения', zh: "不交替填充方向" },
  zaa_enabled: { en: 'Z contouring enabled', ru: 'Включить Z-контурирование', zh: '启用 Z 层抗锯齿' },
  zaa_min_z: { en: 'Minimum Z height', ru: 'Минимальная высота Z', zh: '最小 Z 高度' },
  zaa_minimize_perimeter_height: { en: 'Minimize wall height angle', ru: 'Угол уменьшения высоты стенки', zh: '最小化墙高角度' },
  accel_to_decel_enable: { en: 'Enable accel_to_decel', ru: 'Включить accel_to_decel', zh: '启用制动速度' },
  accel_to_decel_factor: { en: 'accel_to_decel factor', ru: 'Коэффициент accel_to_decel', zh: 'accel_to_decel 系数' },
  adaptive_layer_height: { en: 'Adaptive layer height', ru: 'Адаптивная высота слоя', zh: '自适应层高' },
  alternate_extra_wall: { en: 'Alternate extra wall', ru: 'Чередующийся доп. периметр', zh: '交替添加额外内墙' },
  bottom_shell_thickness: { en: 'Bottom shell thickness', ru: 'Толщина оболочки снизу', zh: '底部壳体厚度' },
  bottom_solid_infill_flow_ratio: { en: 'Bottom surface flow ratio', ru: 'Поток нижней поверхности', zh: '底部表面流量比例' },
  bottom_surface_pattern: { en: 'Bottom surface pattern', ru: 'Шаблон заполнения нижней поверхности', zh: '底面图案' },
  bridge_acceleration: { en: 'Bridge', ru: 'Мосты', zh: '桥接' },
  bridge_angle: { en: 'External bridge infill direction', ru: 'Угол внешних мостов', zh: '外部桥接填充方向' },
  bridge_density: { en: 'External bridge density', ru: 'Плотность внешних мостов', zh: '外部桥接密度' },
  bridge_flow: { en: 'Bridge flow ratio', ru: 'Поток внешних мостов', zh: '桥接流量' },
  bridge_no_support: { en: 'Don\'t support bridges', ru: 'Не печатать поддержки под мостами', zh: '不支撑桥接' },
  brim_ears_detection_length: { en: 'Brim ear detection radius', ru: 'Радиус обнаружения ушек', zh: '圆盘检测半径' },
  brim_ears_max_angle: { en: 'Brim ear max angle', ru: 'Максимальный угол ушек', zh: '圆盘最大角度' },
  brim_object_gap: { en: 'Brim-object gap', ru: 'Смещение каймы', zh: 'Brim与模型的间隙' },
  brim_type: { en: 'Brim type', ru: 'Тип каймы', zh: 'Brim类型' },
  brim_use_efc_outline: { en: 'Brim follows compensated outline', ru: 'Учитывать сдвиг контура', zh: 'Brim遵循补偿轮廓' },
  calib_flowrate_topinfill_special_order: { en: 'Ironing Type', ru: 'Тип разглаживания', zh: '熨烫类型' },
  counterbore_hole_bridging: { en: 'Bridge counterbore holes', ru: 'Опора отверстий в мостах', zh: '沉孔搭桥' },
  default_jerk: { en: 'Default', ru: 'По умолчанию', zh: '默认' },
  default_junction_deviation: { en: 'Junction deviation', ru: 'Junction deviation', zh: '结点偏差' },
  detect_narrow_internal_solid_infill: { en: 'Detect narrow internal solid infill', ru: 'Оптимизация заполнения узких мест', zh: '识别狭窄内部实心填充' },
  detect_overhang_wall: { en: 'Detect overhang wall', ru: 'Обнаруживать нависающие периметры', zh: '识别悬空外墙' },
  dont_filter_internal_bridges: { en: 'Filter out small internal bridges', ru: 'Убрать небольшие внутренние мосты (beta)', zh: '过滤掉小的内部桥接' },
  draft_shield: { en: 'Draft shield', ru: 'Защитный кожух', zh: '风挡' },
  elefant_foot_compensation: { en: 'Elephant foot compensation', ru: 'Компенсация «слоновьей ноги»', zh: '象脚补偿' },
  enable_extra_bridge_layer: { en: 'Extra bridge layers (beta)', ru: 'Двухслойные мосты (beta)', zh: '额外桥层（测试版）' },
  enable_overhang_speed: { en: 'Slow down for overhang', ru: 'Замедляться на нависаниях', zh: '悬垂降速' },
  enable_prime_tower: { en: 'Enable prime tower', ru: 'Включить prime tower', zh: '启用擦拭塔' },
  enable_tower_interface_cooldown_during_tower: { en: 'Cool down from interface boost during prime tower', ru: 'Ранний сброс температуры', zh: '擦拭塔期间从接触层加速状态冷却' },
  enforce_support_layers: { en: 'Enforce support for the first layers', ru: 'Поддержка первых слоёв', zh: '强制前几层生成支撑' },
  ensure_vertical_shell_thickness: { en: 'Ensure vertical shell thickness', ru: 'Сохранение толщины вертикальной оболочки', zh: '确保垂直外壳厚度' },
  exclude_object: { en: 'Exclude objects', ru: 'Исключение объектов', zh: '对象排除' },
  extra_perimeters_on_overhangs: { en: 'Extra perimeters on overhangs', ru: 'Дополнительные периметры на нависаниях', zh: '悬垂上的额外周长' },
  extrusion_rate_smoothing_external_perimeter_only: { en: 'Apply only on external features', ru: 'Применять только к видимым элементам', zh: '仅应用于外部特征' },
  filename_format: { en: 'Filename format', ru: 'Формат имени файла', zh: '文件名格式' },
  fill_multiline: { en: 'Sparse infill pattern', ru: 'Шаблон заполнения', zh: '稀疏填充图案' },
  filter_out_gap_fill: { en: 'Filter out tiny gaps', ru: 'Минимальная длина щели', zh: '忽略微小间隙' },
  first_layer_flow_ratio: { en: 'First layer flow ratio', ru: 'Первый слой модели', zh: '第一层流量比' },
  flush_into_objects: { en: 'Flush into this object', ru: 'Прочищать в эту модель', zh: '冲刷到这个对象' },
  flush_into_support: { en: 'Flush into objects\' support', ru: 'Прочистка в поддержку', zh: '冲刷到对象的支撑' },
  fuzzy_skin: { en: 'Fuzzy Skin', ru: 'Нечёткая оболочка', zh: '绒毛表面' },
  fuzzy_skin_first_layer: { en: 'Apply fuzzy skin to first layer', ru: 'Применять на первом слое', zh: '绒毛表面应用至首层' },
  fuzzy_skin_mode: { en: 'Fuzzy skin generator mode', ru: 'Метод создания оболочки', zh: '绒毛表面生成器模式' },
  fuzzy_skin_noise_type: { en: 'Fuzzy skin noise type', ru: 'Алгоритм генерации', zh: '绒毛噪波类型' },
  fuzzy_skin_octaves: { en: 'Fuzzy Skin Noise Octaves', ru: 'Количество октав нечёткой оболочки', zh: '绒毛噪波倍频' },
  fuzzy_skin_persistence: { en: 'Fuzzy skin noise persistence', ru: 'Затухание шума нечёткой оболочки', zh: '绒毛噪波持续性' },
  fuzzy_skin_point_distance: { en: 'Fuzzy skin point distance', ru: 'Длина сегментов', zh: '绒毛表面点间距' },
  fuzzy_skin_scale: { en: 'Fuzzy skin feature size', ru: 'Размер элемента нечёткой оболочки', zh: '绒毛表面特征尺寸' },
  fuzzy_skin_thickness: { en: 'Fuzzy skin thickness', ru: 'Максимальное отклонение', zh: '绒毛表面厚度' },
  gap_fill_flow_ratio: { en: 'Gap fill flow ratio', ru: 'Заполнение щелей', zh: '间隙填充流量比' },
  gap_fill_target: { en: 'Apply gap fill', ru: 'Заполнение щелей', zh: '启用间隙填充' },
  gap_infill_speed: { en: 'Gap infill', ru: 'Заполнение щелей', zh: '填缝' },
  gcode_add_line_number: { en: 'Add line number', ru: 'Нумеровать строки', zh: '标注行号' },
  gcode_comments: { en: 'Verbose G-code', ru: 'Подробный G-код', zh: '注释G-code' },
  gcode_label_objects: { en: 'Label objects', ru: 'Помечать модели', zh: '标注模型' },
  hole_to_polyhole: { en: 'Convert holes to polyholes', ru: 'Многогранные отверстия', zh: '将圆孔转换为多边型孔' },
  hole_to_polyhole_threshold: { en: 'Polyhole detection margin', ru: 'Предел обнаружения', zh: '多边型孔检测边缘' },
  hole_to_polyhole_twisted: { en: 'Polyhole twist', ru: 'Скручивание многогранника', zh: '扭曲多边型孔' },
  independent_support_layer_height: { en: 'Independent support layer height', ru: 'Независимая высота слоя поддержки', zh: '支撑独立层高' },
  infill_anchor_max: { en: 'Maximum length of the infill anchor', ru: 'Предел стыковки линий шаблона', zh: '填充锚线的最大长度' },
  infill_combination: { en: 'Infill combination', ru: 'Объединение слоёв заполнения', zh: '合并填充' },
  infill_combination_max_layer_height: { en: 'Infill combination - Max layer height', ru: 'Предел высоты объединённого слоя', zh: '填充组合 - 最大层高' },
  infill_direction: { en: 'Sparse infill direction', ru: 'Угол шаблона заполнения', zh: '稀疏填充方向' },
  infill_jerk: { en: 'Infill', ru: 'Заполнение', zh: '填充' },
  infill_overhang_angle: { en: 'Sparse infill anchor length', ru: 'Длина привязок шаблона заполнения', zh: '稀疏填充锚线长度' },
  infill_wall_overlap: { en: 'Infill/Wall overlap', ru: 'Перекрытие заполнения с периметром', zh: '填充/墙 重叠' },
  initial_layer_acceleration: { en: 'First layer', ru: 'Первый слой', zh: '首层' },
  initial_layer_jerk: { en: 'First layer', ru: 'Первый слой', zh: '首层' },
  initial_layer_line_width: { en: 'First layer', ru: 'Первый слой', zh: '首层' },
  initial_layer_min_bead_width: { en: 'First layer minimum wall width', ru: 'Минимальная ширина периметра первого слоя', zh: '首层最小墙宽度' },
  initial_layer_travel_speed: { en: 'First layer travel speed', ru: 'Холостые перемещения', zh: '首层空驶速度' },
  inner_wall_acceleration: { en: 'Inner wall', ru: 'Внутренние периметры', zh: '内墙' },
  inner_wall_flow_ratio: { en: 'Inner wall flow ratio', ru: 'Внутренние периметры', zh: '内壁流量比' },
  inner_wall_jerk: { en: 'Inner wall', ru: 'Внутренние периметры', zh: '内墙' },
  inner_wall_line_width: { en: 'Inner wall', ru: 'Внутренние периметры', zh: '内墙' },
  internal_bridge_angle: { en: 'Internal bridge infill direction', ru: 'Угол внутренних мостов', zh: '内部桥接填充方向' },
  internal_bridge_density: { en: 'Internal bridge density', ru: 'Плотность внутренних мостов', zh: '内部桥接密度' },
  internal_bridge_flow: { en: 'Internal bridge flow ratio', ru: 'Поток внутренних мостов', zh: '内部搭桥流量比例' },
  internal_bridge_speed: { en: 'Internal', ru: 'Внутренние', zh: '内部' },
  internal_solid_infill_acceleration: { en: 'Internal solid infill', ru: 'Сплошное заполнение', zh: '内部实心填充' },
  internal_solid_infill_flow_ratio: { en: 'Internal solid infill flow ratio', ru: 'Сплошное заполнение', zh: '内部固体填充流动比' },
  internal_solid_infill_line_width: { en: 'Internal solid infill', ru: 'Сплошное заполнение', zh: '内部实心填充' },
  ironing_angle_fixed: { en: 'Fixed ironing angle', ru: 'Фиксированный угол разглаживания', zh: '固定角度熨烫' },
  ironing_flow: { en: 'Ironing flow', ru: 'Поток', zh: '熨烫流量' },
  line_width: { en: 'Default', ru: 'По умолчанию', zh: '默认' },
  make_overhang_printable: { en: 'Make overhangs printable', ru: 'Делать нависания пригодными для печати', zh: '悬垂可打印化' },
  make_overhang_printable_angle: { en: 'Make overhangs printable - Maximum angle', ru: 'Делать нависания пригодными для печати под максимальным углом', zh: '悬垂可打印化的最大角度' },
  make_overhang_printable_hole_size: { en: 'Make overhangs printable - Hole area', ru: 'Делать нависания отверстий пригодными для печати', zh: '最大孔洞面积' },
  max_bridge_length: { en: 'Max bridge length', ru: 'Максимальный интервал опор', zh: '最大桥接长度' },
  max_travel_detour_distance: { en: 'Avoid crossing walls - Max detour length', ru: 'Максимальная длина обхода', zh: '避免跨越外墙-最大绕行长度' },
  max_volumetric_extrusion_rate_slope: { en: 'Extrusion rate smoothing', ru: 'Сглаживание подачи', zh: '平滑挤出率' },
  max_volumetric_extrusion_rate_slope_segment_length: { en: 'Smoothing segment length', ru: 'Длина сглаживающего сегмента', zh: '平滑段长度' },
  min_bead_width: { en: 'Minimum wall width', ru: 'Минимальная ширина периметра', zh: '最窄墙宽度' },
  min_feature_size: { en: 'Minimum feature size', ru: 'Минимальный размер элемента', zh: '最小特征尺寸' },
  min_length_factor: { en: 'Minimum wall length', ru: 'Минимальная длина периметра', zh: '最短墙长度' },
  min_skirt_length: { en: 'Skirt minimum extrusion length', ru: 'Минимальная длина юбки', zh: '裙边最小挤出长度' },
  min_width_top_surface: { en: 'One wall threshold', ru: 'Порог одного периметра', zh: '单层墙阈值' },
  minimum_sparse_infill_area: { en: 'Minimum sparse infill threshold', ru: 'Мин. порог разреженного заполнения', zh: '稀疏填充最小阈值' },
  only_one_wall_first_layer: { en: 'Only one wall on first layer', ru: 'Только один периметр на первом слое', zh: '首层仅单层墙' },
  only_one_wall_top: { en: 'Only one wall on top surfaces', ru: 'Только один периметр на верхней поверхности', zh: '顶面单层墙' },
  ooze_prevention: { en: 'Enable ooze prevention', ru: 'Включить защиту от подтекания', zh: '启用 Ooze 预防' },
  outer_wall_acceleration: { en: 'Outer wall', ru: 'Внешние периметры', zh: '外墙' },
  outer_wall_flow_ratio: { en: 'Outer wall flow ratio', ru: 'Внешние периметры', zh: '外壁流量比' },
  outer_wall_jerk: { en: 'Outer wall', ru: 'Внешние периметры', zh: '外墙' },
  outer_wall_line_width: { en: 'Outer wall', ru: 'Внешние периметры', zh: '外墙' },
  overhang_flow_ratio: { en: 'Overhang flow ratio', ru: 'Нависания', zh: '悬垂流量比' },
  overhang_reverse: { en: 'Reverse on even', ru: 'Реверс на чётных слоях', zh: '反转偶数层悬垂方向' },
  overhang_reverse_internal_only: { en: 'Reverse only internal perimeters', ru: 'Реверс только для внутренних периметров', zh: '仅反转内部墙壁' },
  overhang_reverse_threshold: { en: 'Reverse threshold', ru: 'Порог для реверса', zh: '反转阈值' },
  post_process: { en: 'Post-processing Scripts', ru: 'Скрипты постобработки', zh: '后处理脚本' },
  precise_outer_wall: { en: 'Precise wall', ru: 'Точные периметры', zh: '精准外墙尺寸' },
  preheat_steps: { en: 'Preheat steps', ru: 'Шагов преднагрева', zh: '预热步骤' },
  preheat_time: { en: 'Preheat time', ru: 'Время преднагрева', zh: '预热时间' },
  prime_tower_brim_width: { en: 'Brim width', ru: 'Ширина каймы', zh: 'Brim宽度' },
  prime_tower_enable_framework: { en: 'Internal ribs', ru: 'Внутренние рёбра', zh: '内部加强筋' },
  prime_tower_infill_gap: { en: 'Flush into objects\' infill', ru: 'Прочистка в заполнение', zh: '冲刷到对象的填充' },
  prime_tower_skip_points: { en: 'Enable tower interface features', ru: 'Улучшенная адгезия', zh: '启用擦拭塔接触层功能' },
  prime_tower_width: { en: 'Width', ru: 'Ширина', zh: '宽度' },
  prime_volume: { en: 'Prime volume', ru: 'Объём сброса материала на черновой башне', zh: '清理量' },
  print_flow_ratio: { en: 'Flow ratio', ru: 'Коэффициент потока', zh: '流量比例' },
  print_order: { en: 'Intra-layer order', ru: 'Очерёдность моделей', zh: '层内打印顺序' },
  raft_expansion: { en: 'Raft expansion', ru: 'Расширение подложки', zh: '筏层扩展' },
  raft_first_layer_density: { en: 'First layer density', ru: 'Плотность первого слоя', zh: '首层密度' },
  raft_first_layer_expansion: { en: 'First layer expansion', ru: 'Расширение первого слоя', zh: '首层扩展' },
  reduce_infill_retraction: { en: 'Reduce infill retraction', ru: 'Откат только при пересечении периметров', zh: '减小填充回抽' },
  role_based_wipe_speed: { en: 'Role base wipe speed', ru: 'Местная скорость очистки', zh: '自动擦拭速度' },
  scarf_angle_threshold: { en: 'Conditional angle threshold', ru: 'Порог угла для косого шва', zh: '角度阈值' },
  scarf_joint_flow_ratio: { en: 'Scarf joint flow ratio', ru: 'Поток косого шва', zh: '斜拼接缝流量' },
  scarf_joint_speed: { en: 'Scarf joint speed', ru: 'Скорость косого шва', zh: '斜拼接缝速度' },
  scarf_overhang_threshold: { en: 'Conditional overhang threshold', ru: 'Порог нависания', zh: '悬垂阈值' },
  seam_gap: { en: 'Seam gap', ru: 'Зазор шва', zh: '接缝间隔' },
  seam_slope_conditional: { en: 'Conditional scarf joint', ru: 'Ограничения косого шва', zh: '选择性应用斜拼接缝' },
  seam_slope_entire_loop: { en: 'Scarf around entire wall', ru: 'Косой шов вдоль всего периметра', zh: '围绕整个围墙' },
  seam_slope_inner_walls: { en: 'Scarf joint for inner walls', ru: 'Косой шов для внутренних периметров', zh: '应用斜拼于内墙' },
  seam_slope_min_length: { en: 'Scarf length', ru: 'Длина косого шва', zh: '斜拼接缝长度' },
  seam_slope_start_height: { en: 'Scarf start height', ru: 'Начальная высота косого шва', zh: '斜拼接缝起始高度' },
  seam_slope_steps: { en: 'Scarf steps', ru: 'Шагов косого шва', zh: '斜拼段数' },
  seam_slope_type: { en: 'Scarf joint seam (beta)', ru: 'Косой шов (beta)', zh: '斜拼接缝（试验）' },
  set_other_flow_ratios: { en: 'Set other flow ratios', ru: 'Другие настройки потока', zh: '设置其他流量比' },
  single_extruder_multi_material_priming: { en: 'Prime all printing extruders', ru: 'Подготовка всех печатающих экструдеров', zh: '所有挤出机画线' },
  single_loop_draft_shield: { en: 'Single loop after first layer', ru: 'Один контур после первого слоя', zh: '首层后单圈' },
  skin_infill_line_width: { en: 'Skin line width', ru: 'Ширина линии оболочки', zh: '外壳线宽' },
  skirt_distance: { en: 'Skirt distance', ru: 'Смещение юбки', zh: '裙边距离' },
  skirt_height: { en: 'Skirt height', ru: 'Слоёв юбки', zh: '裙边高度' },
  skirt_speed: { en: 'Skirt speed', ru: 'Скорость юбки', zh: '裙边速度' },
  skirt_start_angle: { en: 'Skirt start point', ru: 'Начальная точка юбки', zh: '裙边起始点' },
  skirt_type: { en: 'Skirt type', ru: 'Тип юбки', zh: '裙边类型' },
  slice_closing_radius: { en: 'Slice gap closing radius', ru: 'Радиус закрытия зазоров полигональной сетки', zh: '切片间隙闭合半径' },
  slicing_mode: { en: 'Slicing Mode', ru: 'Режим нарезки', zh: '切片模式' },
  slow_down_layers: { en: 'Number of slow layers', ru: 'Количество медленных слоёв', zh: '慢速层数量' },
  slowdown_for_curled_perimeters: { en: 'Slow down for curled perimeters', ru: 'Замедляться на изогнутых периметрах', zh: '翘边降速' },
  small_area_infill_flow_compensation: { en: 'Small area flow compensation (beta)', ru: 'Компенсация потока небольших областей (beta)', zh: '小区域填充流量补偿（试验）' },
  small_area_infill_flow_compensation_model: { en: 'Flow Compensation Model', ru: 'Модель компенсации потока', zh: '流量补偿模型' },
  small_perimeter_speed: { en: 'Small perimeters', ru: 'Короткие периметры', zh: '微小部位' },
  small_perimeter_threshold: { en: 'Small perimeters threshold', ru: 'Порог коротких периметров', zh: '微小部位周长阈值' },
  solid_infill_direction: { en: 'Solid infill direction', ru: 'Угол шаблона сплошного заполнения', zh: '实心填充方向' },
  solid_infill_filament: { en: 'Solid infill', ru: 'Сплошное заполнение', zh: '实心填充' },
  sparse_infill_acceleration: { en: 'Sparse infill', ru: 'Заполнение', zh: '稀疏填充' },
  sparse_infill_flow_ratio: { en: 'Sparse infill flow ratio', ru: 'Заполнение', zh: '稀疏填充流量比' },
  sparse_infill_line_width: { en: 'Sparse infill', ru: 'Заполнение', zh: '稀疏填充' },
  spiral_finishing_flow_ratio: { en: 'Spiral finishing flow ratio', ru: 'Поток конца контура', zh: '螺旋结束流量比' },
  spiral_mode_max_xy_smoothing: { en: 'Max XY Smoothing', ru: 'Радиус выборки', zh: '最大XY平滑阈值' },
  spiral_mode_smooth: { en: 'Smooth Spiral', ru: 'Сглаживание слоёв вазы', zh: '光滑螺旋模式' },
  spiral_starting_flow_ratio: { en: 'Spiral starting flow ratio', ru: 'Поток начала контура', zh: '螺旋开始流量比' },
  staggered_inner_seams: { en: 'Staggered inner seams', ru: 'Смещать внутренние швы', zh: '交错的内墙接缝' },
  standby_temperature_delta: { en: 'Temperature variation', ru: 'Разница температур', zh: '软化温度' },
  support_line_width: { en: 'Support', ru: 'Поддержки', zh: '支撑' },
  support_angle: { en: 'Pattern angle', ru: 'Угол шаблона поддержки', zh: '图案角度' },
  support_base_pattern: { en: 'Base pattern', ru: 'Шаблон поддержки', zh: '支撑主体图案' },
  support_base_pattern_spacing: { en: 'Base pattern spacing', ru: 'Отступ между линиями поддержки', zh: '主体图案线距' },
  support_bottom_interface_spacing: { en: 'Bottom interface spacing', ru: 'Отступ между линиями связующего слоя снизу', zh: '底部接触面线距' },
  support_bottom_z_distance: { en: 'Bottom Z distance', ru: 'Зазор поддержки снизу', zh: '底部Z距离' },
  support_critical_regions_only: { en: 'Ignore small overhangs', ru: 'Игнорировать небольшие нависания', zh: '忽略微小悬垂' },
  support_expansion: { en: 'Normal Support expansion', ru: 'Горизонтальное расширение поддержки', zh: '普通支撑拓展' },
  support_flow_ratio: { en: 'Support flow ratio', ru: 'Поддержки', zh: '支撑流量比' },
  support_interface_bottom_layers: { en: 'Bottom interface layers', ru: 'Связующие слои снизу', zh: '底部接触面层数' },
  support_interface_flow_ratio: { en: 'Support interface flow ratio', ru: 'Интерфейс поддержек', zh: '支撑面流量比例' },
  support_interface_loop_pattern: { en: 'Interface use loop pattern', ru: 'Связующий слой петлями', zh: '接触面采用圈形走线。' },
  support_interface_not_for_body: { en: 'Support', ru: 'Поддержки', zh: '支撑' },
  support_interface_pattern: { en: 'Interface pattern', ru: 'Шаблон связующего слоя', zh: '支撑面图案' },
  support_interface_spacing: { en: 'Top interface spacing', ru: 'Отступ между линиями связующего слоя сверху', zh: '顶部接触面线距' },
  support_interface_speed: { en: 'Support interface', ru: 'Связующий слой', zh: '支撑面' },
  support_interface_top_layers: { en: 'Top interface layers', ru: 'Связующие слои сверху', zh: '顶部接触面层数' },
  support_ironing: { en: 'Ironing Support Interface', ru: 'Разглаживать связующий слой поддержки', zh: '支撑界面熨烫' },
  support_ironing_flow: { en: 'Support Ironing flow', ru: 'Поток разглаживания поддержки', zh: '支撑熨烫流量' },
  support_ironing_spacing: { en: 'Support Ironing line spacing', ru: 'Расстояние между линиями разглаживания поддержки', zh: '支撑熨烫线间距' },
  support_object_first_layer_gap: { en: 'Support/object first layer gap', ru: 'Зазор между моделью и поддержкой на первом слое', zh: '支撑/对象首层间距' },
  support_object_xy_distance: { en: 'Support/object XY distance', ru: 'Зазор между моделью и поддержкой по XY', zh: '支撑/模型xy间距' },
  support_on_build_plate_only: { en: 'On build plate only', ru: 'Поддержка только от стола', zh: '仅在打印板生成' },
  support_speed: { en: 'Support', ru: 'Поддержки', zh: '支撑' },
  support_style: { en: 'Style', ru: 'Стиль', zh: '样式' },
  support_threshold_overlap: { en: 'Threshold overlap', ru: 'Порог перекрытия', zh: '阈值支撑比例' },
  support_top_z_distance: { en: 'Top Z distance', ru: 'Зазор поддержки сверху', zh: '顶部Z距离' },
  skeleton_infill_line_width: { en: 'Skeleton line width', ru: 'Ширина линии каркаса', zh: '骨架线宽' },
  thick_bridges: { en: 'Thick external bridges', ru: 'Толстые внешние мосты', zh: '外部搭桥用厚桥' },
  thick_internal_bridges: { en: 'Thick internal bridges', ru: 'Толстые внутренние мосты', zh: '内部搭桥用厚桥' },
  timelapse_type: { en: 'Timelapse', ru: 'Таймлапсы', zh: '延时摄影' },
  top_bottom_infill_wall_overlap: { en: 'Top/Bottom solid infill/wall overlap', ru: 'Перекрытие заполнения поверхности с периметром', zh: '顶/底部实心填充/墙重叠率' },
  top_shell_thickness: { en: 'Top shell thickness', ru: 'Толщина оболочки сверху', zh: '顶部壳体厚度' },
  top_solid_infill_flow_ratio: { en: 'Top surface flow ratio', ru: 'Поток верхней поверхности', zh: '顶部表面流量比例' },
  top_surface_acceleration: { en: 'Top surface', ru: 'Верхняя поверхность', zh: '顶面' },
  top_surface_density: { en: 'Top surface density', ru: 'Плотность верхней поверхности', zh: '顶面密度' },
  top_surface_jerk: { en: 'Top surface', ru: 'Верхняя поверхность', zh: '顶面' },
  top_surface_line_width: { en: 'Top surface', ru: 'Верхняя поверхность', zh: '顶面' },
  top_surface_pattern: { en: 'Top surface pattern', ru: 'Шаблон заполнения верхней поверхности', zh: '顶面图案' },
  top_surface_speed: { en: 'Top surface', ru: 'Верхняя поверхность', zh: '顶面' },
  travel_jerk: { en: 'Travel', ru: 'Перемещения', zh: '空驶' },
  travel_speed_z: { en: 'Z travel', ru: 'Перемещение по Z', zh: 'Z 向空驶' },
  tree_support_angle_slow: { en: 'Preferred Branch Angle', ru: 'Основной наклон ветвей', zh: '首选分支角度' },
  tree_support_auto_brim: { en: 'Auto brim width', ru: 'Автоширина каймы', zh: '自动裙边宽度' },
  tree_support_branch_angle: { en: 'Tree support branch angle', ru: 'Макс. наклон ветвей', zh: '树状支撑分支角度' },
  tree_support_branch_angle_organic: { en: 'Tree support branch angle', ru: 'Макс. наклон ветвей', zh: '树状支撑分支角度' },
  tree_support_branch_diameter_angle: { en: 'Branch Diameter Angle', ru: 'Конусность поддержки', zh: '分支直径的角度' },
  tree_support_branch_diameter_organic: { en: 'Support wall loops', ru: 'Периметры поддержки', zh: '支撑外墙层数' },
  tree_support_branch_distance_organic: { en: 'Branch Density', ru: 'Плотность ветвей', zh: '分支密度' },
  tree_support_brim_width: { en: 'Tree support brim width', ru: 'Ширина каймы древовидной поддержки', zh: '树状支撑裙边宽度' },
  tree_support_tip_diameter: { en: 'Tip Diameter', ru: 'Диаметр кончиков ветвей', zh: '尖端直径' },
  wall_direction: { en: 'Wall loop direction', ru: 'Направление печати периметров', zh: '围墙打印方向' },
  wall_distribution_count: { en: 'Wall distribution count', ru: 'Количество изменяемых периметров', zh: '墙分布计数' },
  wall_filament: { en: 'Walls', ru: 'Периметры', zh: '墙' },
  wall_generator: { en: 'Wall generator', ru: 'Генератор периметров', zh: '墙生成器' },
  wall_sequence: { en: 'Walls printing order', ru: 'Порядок печати периметров', zh: '墙顺序' },
  wall_transition_angle: { en: 'Wall transitioning threshold angle', ru: 'Пороговый угол перехода между периметрами', zh: '墙过渡阈值角度' },
  wall_transition_filter_deviation: { en: 'Wall transitioning filter margin', ru: 'Граница фильтрации переходов между периметрами', zh: '墙过渡过滤间距' },
  wall_transition_length: { en: 'Wall transition length', ru: 'Длина перехода между периметрами', zh: '墙过渡长度' },
  wipe_before_external_loop: { en: 'Wipe before external loop', ru: 'Смещённая подача перед внешним периметром', zh: '额外的外墙打印前擦拭' },
  wipe_on_loops: { en: 'Wipe on loops', ru: 'Сброс давления на шве', zh: '闭环擦拭' },
  wipe_speed: { en: 'Wipe speed', ru: 'Скорость очистки', zh: '擦拭速度' },
  wipe_tower_bridging: { en: 'Maximal bridging distance', ru: 'Максимальная длина моста', zh: '最大桥接距离' },
  wipe_tower_cone_angle: { en: 'Stabilization cone apex angle', ru: 'Угол вершины стабилизирующего конуса', zh: '稳定锥体顶角' },
  wipe_tower_extra_flow: { en: 'Extra flow for purging', ru: 'Дополнительный поток для очистки', zh: '额外冲刷量' },
  wipe_tower_extra_spacing: { en: 'Wipe tower purge lines spacing', ru: 'Расстояние между линиями очистки черновой башни', zh: '擦拭塔冲刷线间距' },
  wipe_tower_fillet_wall: { en: 'Wipe tower', ru: 'Черновая башня', zh: '擦拭塔' },
  wipe_tower_max_purge_speed: { en: 'Maximum wipe tower print speed', ru: 'Макс. скорость печати черновой башни', zh: '擦拭塔最大打印速度' },
  wipe_tower_no_sparse_layers: { en: 'No sparse layers (beta)', ru: 'Без разреженных слоёв (beta)', zh: '无稀疏层 （实验功能）' },
  wipe_tower_rotation_angle: { en: 'Wipe tower rotation angle', ru: 'Угол поворота черновой башни', zh: '擦拭塔旋转角度' },
  wipe_tower_wall_type: { en: 'Wall type', ru: 'Форма черновой башни', zh: '墙类型' },
  wiping_volumes_extruders: { en: 'Purging volumes - load/unload volumes', ru: 'Объём очистки - Объём загрузки/выгрузки', zh: '清理量 - 加载/卸载量' },
  xy_contour_compensation: { en: 'X-Y contour compensation', ru: 'Расширение контура слоя', zh: 'X-Y 外轮廓尺寸补偿' },
  xy_hole_compensation: { en: 'X-Y hole compensation', ru: 'Расширение пустот в слое', zh: 'X-Y 孔洞尺寸补偿' },
};
export const ORCA_ADVANCED_ENUM_OPTIONS: Record<string, string[]> = {
  adaptive_infill_mode: enumValues(`
disabled
distance_warp
smooth_blend
stepped_shells
lobes
normal_z
normal_y
normal_x
`),
  adaptive_infill_gradient: enumValues(`
linear
quadratic
exponential
`),
  bottom_surface_fill_order: enumValues(`
default
outward
inward
`),
  center_of_surface_pattern: enumValues(`
each_surface
each_model
each_assembly
`),
  top_surface_fill_order: enumValues(`
default
outward
inward
`),
  top_surface_expansion_direction: enumValues(`
inward_and_outward
inward
outward
`),
  toolchange_ordering: enumValues(`
default
cyclic
`),
  slicing_mode: enumValues(`
regular
even_odd
close_holes
`),
  ensure_vertical_shell_thickness: enumValues(`
none
ensure_critical_only
ensure_moderate
ensure_all
`),
  wall_direction: enumValues(`
auto
ccw
cw
`),
  wall_sequence: enumValues(`
inner wall/outer wall
outer wall/inner wall
inner-outer-inner wall
`),
  top_surface_pattern: enumValues(`
monotonic
monotonicline
rectilinear
alignedrectilinear
concentric
hilbertcurve
archimedeanchords
octagramspiral
`),
  bottom_surface_pattern: enumValues(`
monotonic
monotonicline
rectilinear
alignedrectilinear
concentric
hilbertcurve
archimedeanchords
octagramspiral
`),
  counterbore_hole_bridging: enumValues(`
none
partiallybridge
sacrificiallayer
`),
  internal_solid_infill_pattern: enumValues(`
monotonic
monotonicline
rectilinear
alignedrectilinear
concentric
hilbertcurve
archimedeanchords
octagramspiral
`),
  gap_fill_target: enumValues(`
everywhere
topbottom
nowhere
`),
  ironing_pattern: enumValues(`
rectilinear
concentric
`),
  support_ironing_pattern: enumValues(`
rectilinear
concentric
`),
  fuzzy_skin: enumValues(`
none
external
all
allwalls
disabled_fuzzy
`),
  fuzzy_skin_noise_type: enumValues(`
classic
perlin
billow
ridgedmulti
voronoi
`),
  fuzzy_skin_mode: enumValues(`
displacement
extrusion
combined
`),
  skirt_type: enumValues(`
combined
perobject
`),
  draft_shield: enumValues(`
disabled
enabled
`),
  brim_type: enumValues(`
auto_brim
brim_ears
painted
outer_only
inner_only
outer_and_inner
no_brim
`),
  support_base_pattern: enumValues(`
default
rectilinear
rectilinear-grid
honeycomb
lightning
hollow
`),
  support_style: enumValues(`
default
grid
snug
organic
tree_slim
tree_strong
tree_hybrid
`),
  support_interface_pattern: enumValues(`
auto
rectilinear
concentric
rectilinear_interlaced
grid
`),
  dont_filter_internal_bridges: enumValues(`
disabled
limited
nofilter
`),
  enable_extra_bridge_layer: enumValues(`
disabled
external_bridge_only
internal_bridge_only
apply_to_all
`),
  print_sequence: enumValues(`
by layer
by object
`),
  print_order: enumValues(`
default
as_obj_list
`),
  timelapse_type: enumValues(`
0
1
`),
  wall_generator: enumValues(`
classic
arachne
`),
  wipe_tower_wall_type: enumValues(`
rectangle
cone
rib
`),
  seam_slope_type: enumValues(`
none
external
all
`),
};

export const ORCA_ADVANCED_ENUM_LABELS: Record<string, Record<string, OrcaLabel>> = {
  adaptive_infill_mode: {
    disabled: { en: 'Disabled', ru: 'Отключено', zh: '禁用' },
    distance_warp: { en: 'Distance warp', ru: 'Деформация по расстоянию', zh: '距离扭曲' },
    smooth_blend: { en: 'Smooth blend', ru: 'Плавное смешивание', zh: '平滑混合' },
    stepped_shells: { en: 'Stepped shells', ru: 'Ступенчатые оболочки', zh: '阶梯外壳' },
    lobes: { en: 'Lobes', ru: 'Доли', zh: '波瓣' },
    normal_z: { en: 'Normal Z', ru: 'Нормаль Z', zh: '法线 Z' },
    normal_y: { en: 'Normal Y', ru: 'Нормаль Y', zh: '法线 Y' },
    normal_x: { en: 'Normal X', ru: 'Нормаль X', zh: '法线 X' },
  },
  adaptive_infill_gradient: {
    linear: { en: 'Linear', ru: 'Линейный', zh: '线性' },
    quadratic: { en: 'Quadratic', ru: 'Квадратичный', zh: '二次' },
    exponential: { en: 'Exponential', ru: 'Экспоненциальный', zh: '指数' },
  },
  bottom_surface_fill_order: {
    default: { en: 'Default', ru: 'По умолчанию', zh: '默认' },
    outward: { en: 'Outward', ru: 'Наружу', zh: '向外' },
    inward: { en: 'Inward', ru: 'Внутрь', zh: '向内' },
  },
  center_of_surface_pattern: {
    each_surface: { en: 'Each surface', ru: 'Каждой поверхности', zh: '每个表面' },
    each_model: { en: 'Each model', ru: 'Каждой модели', zh: '每个模型' },
    each_assembly: { en: 'Each assembly', ru: 'Каждой сборке', zh: '每个装配体' },
  },
  top_surface_fill_order: {
    default: { en: 'Default', ru: 'По умолчанию', zh: '默认' },
    outward: { en: 'Outward', ru: 'Наружу', zh: '向外' },
    inward: { en: 'Inward', ru: 'Внутрь', zh: '向内' },
  },
  top_surface_expansion_direction: {
    inward_and_outward: { en: 'Inward and outward', ru: 'Внутрь и наружу', zh: '向内和向外' },
    inward: { en: 'Inward', ru: 'Внутрь', zh: '向内' },
    outward: { en: 'Outward', ru: 'Наружу', zh: '向外' },
  },
  toolchange_ordering: {
    default: { en: 'Default', ru: 'По умолчанию', zh: '默认' },
    cyclic: { en: 'Cyclic', ru: 'Циклически', zh: '循环' },
  },
  slicing_mode: {
    regular: { en: 'Regular', ru: 'Обычный', zh: '常规' },
    even_odd: { en: 'Even-odd', ru: 'Чёт-нечёт', zh: '奇偶' },
    close_holes: { en: 'Close holes', ru: 'Закрывать отверстия', zh: '闭孔' },
  },
  ensure_vertical_shell_thickness: {
    none: { en: 'None', ru: 'Нет', zh: '无' },
    ensure_critical_only: { en: 'Critical only', ru: 'Только критичные', zh: '仅关键区域' },
    ensure_moderate: { en: 'Moderate', ru: 'Умеренно', zh: '适量' },
    ensure_all: { en: 'All', ru: 'Везде', zh: '所有' },
  },
  wall_direction: {
    auto: { en: 'Auto', ru: 'Авто', zh: '自动' },
    ccw: { en: 'Counter clockwise', ru: 'Против часовой стрелки', zh: '逆时针' },
    cw: { en: 'Clockwise', ru: 'По часовой стрелке', zh: '顺时针' },
  },
  wall_sequence: {
    'inner wall/outer wall': { en: 'Inner/Outer', ru: 'Внутренний / внешний', zh: '内墙/外墙' },
    'outer wall/inner wall': { en: 'Outer/Inner', ru: 'Внешний / внутренний', zh: '外墙/内墙' },
    'inner-outer-inner wall': { en: 'Inner/Outer/Inner', ru: 'Внутренний / внешний / внутренний', zh: '内墙/外墙/内墙' },
  },
  top_surface_pattern: {
    monotonic: { en: 'Monotonic', ru: 'Монотонный', zh: '单调' },
    monotonicline: { en: 'Monotonic line', ru: 'Монотонные линии', zh: '单调线' },
    rectilinear: { en: 'Rectilinear', ru: 'Прямолинейный', zh: '直线' },
    alignedrectilinear: { en: 'Aligned Rectilinear', ru: 'Выровненный прямолинейный', zh: '直线排列' },
    concentric: { en: 'Concentric', ru: 'Концентрический', zh: '同心' },
    hilbertcurve: { en: 'Hilbert Curve', ru: 'Кривая Гильберта', zh: '希尔伯特曲线' },
    archimedeanchords: { en: 'Archimedean Chords', ru: 'Архимедовы хорды', zh: '阿基米德和弦' },
    octagramspiral: { en: 'Octagram Spiral', ru: 'Восьмиконечная спираль', zh: '八角螺旋' },
  },
  bottom_surface_pattern: {
    monotonic: { en: 'Monotonic', ru: 'Монотонный', zh: '单调' },
    monotonicline: { en: 'Monotonic line', ru: 'Монотонные линии', zh: '单调线' },
    rectilinear: { en: 'Rectilinear', ru: 'Прямолинейный', zh: '直线' },
    alignedrectilinear: { en: 'Aligned Rectilinear', ru: 'Выровненный прямолинейный', zh: '直线排列' },
    concentric: { en: 'Concentric', ru: 'Концентрический', zh: '同心' },
    hilbertcurve: { en: 'Hilbert Curve', ru: 'Кривая Гильберта', zh: '希尔伯特曲线' },
    archimedeanchords: { en: 'Archimedean Chords', ru: 'Архимедовы хорды', zh: '阿基米德和弦' },
    octagramspiral: { en: 'Octagram Spiral', ru: 'Восьмиконечная спираль', zh: '八角螺旋' },
  },
  internal_solid_infill_pattern: {
    monotonic: { en: 'Monotonic', ru: 'Монотонный', zh: '单调' },
    monotonicline: { en: 'Monotonic line', ru: 'Монотонные линии', zh: '单调线' },
    rectilinear: { en: 'Rectilinear', ru: 'Прямолинейный', zh: '直线' },
    alignedrectilinear: { en: 'Aligned Rectilinear', ru: 'Выровненный прямолинейный', zh: '直线排列' },
    concentric: { en: 'Concentric', ru: 'Концентрический', zh: '同心' },
    hilbertcurve: { en: 'Hilbert Curve', ru: 'Кривая Гильберта', zh: '希尔伯特曲线' },
    archimedeanchords: { en: 'Archimedean Chords', ru: 'Архимедовы хорды', zh: '阿基米德和弦' },
    octagramspiral: { en: 'Octagram Spiral', ru: 'Восьмиконечная спираль', zh: '八角螺旋' },
  },
  counterbore_hole_bridging: {
    none: { en: 'None', ru: 'Нет', zh: '无' },
    partiallybridge: { en: 'Partially bridged', ru: 'Частичный мост', zh: '部分搭桥' },
    sacrificiallayer: { en: 'Sacrificial layer', ru: 'Жертвенный слой', zh: '牺牲层' },
  },
  gap_fill_target: {
    everywhere: { en: 'Everywhere', ru: 'Везде', zh: '所有地方' },
    topbottom: { en: 'Top and bottom surfaces', ru: 'Только верх и низ', zh: '仅顶层和底层' },
    nowhere: { en: 'Nowhere', ru: 'Нигде', zh: '不填充' },
  },
  ironing_pattern: {
    rectilinear: { en: 'Rectilinear', ru: 'Прямолинейный', zh: '直线' },
    concentric: { en: 'Concentric', ru: 'Концентрический', zh: '同心' },
  },
  support_ironing_pattern: {
    rectilinear: { en: 'Rectilinear', ru: 'Прямолинейный', zh: '直线' },
    concentric: { en: 'Concentric', ru: 'Концентрический', zh: '同心' },
  },
  fuzzy_skin: {
    none: { en: 'None', ru: 'Нет', zh: '无' },
    external: { en: 'Contour', ru: 'Только контур', zh: '轮廓' },
    all: { en: 'Contour and hole', ru: 'Контур и отверстия', zh: '轮廓和孔' },
    allwalls: { en: 'All walls', ru: 'Все стенки', zh: '所有墙' },
    disabled_fuzzy: { en: 'Disabled', ru: 'Выключено', zh: '禁用' },
  },
  fuzzy_skin_noise_type: {
    classic: { en: 'Classic', ru: 'Классический', zh: '经典' },
    perlin: { en: 'Perlin', ru: 'Перлин', zh: '柏林噪波' },
    billow: { en: 'Billow', ru: 'Billow', zh: '云状噪波' },
    ridgedmulti: { en: 'Ridged Multifractal', ru: 'Ridged Multifractal', zh: '脊状多重分形' },
    voronoi: { en: 'Voronoi', ru: 'Вороной', zh: '维诺图' },
  },
  fuzzy_skin_mode: {
    displacement: { en: 'Displacement', ru: 'Смещение', zh: '位移' },
    extrusion: { en: 'Extrusion', ru: 'Экструзия', zh: '挤出' },
    combined: { en: 'Combined', ru: 'Комбинированный', zh: '合并' },
  },
  skirt_type: {
    combined: { en: 'Combined', ru: 'Общая', zh: '合并' },
    perobject: { en: 'Per object', ru: 'Отдельно для каждой модели', zh: '按对象' },
  },
  draft_shield: {
    disabled: { en: 'Disabled', ru: 'Выключено', zh: '禁用' },
    enabled: { en: 'Enabled', ru: 'Включено', zh: '启用' },
  },
  brim_type: {
    auto_brim: { en: 'Auto', ru: 'Авто', zh: '自动' },
    brim_ears: { en: 'Mouse ear', ru: 'Ушки', zh: '圆盘' },
    painted: { en: 'Painted', ru: 'Нарисованная', zh: '绘制' },
    outer_only: { en: 'Outer brim only', ru: 'Только внешняя кайма', zh: '仅外侧' },
    inner_only: { en: 'Inner brim only', ru: 'Только внутренняя кайма', zh: '仅内侧' },
    outer_and_inner: { en: 'Outer and inner brim', ru: 'Внешняя и внутренняя кайма', zh: '内侧和外侧' },
    no_brim: { en: 'No-brim', ru: 'Без каймы', zh: '无brim' },
  },
  support_base_pattern: {
    default: { en: 'Default', ru: 'По умолчанию', zh: '默认' },
    rectilinear: { en: 'Rectilinear', ru: 'Прямолинейный', zh: '直线' },
    'rectilinear-grid': { en: 'Rectilinear grid', ru: 'Прямолинейная сетка', zh: '直线网格' },
    honeycomb: { en: 'Honeycomb', ru: 'Соты', zh: '蜂窝' },
    lightning: { en: 'Lightning', ru: 'Молния', zh: '闪电' },
    hollow: { en: 'Hollow', ru: 'Полый', zh: '空心' },
  },
  support_style: {
    default: { en: 'Default (Grid/Organic)', ru: 'По умолчанию (сетка / organic)', zh: '默认 (网格/有机)' },
    grid: { en: 'Grid', ru: 'Сетка', zh: '网格' },
    snug: { en: 'Snug', ru: 'Плотная', zh: '紧贴' },
    organic: { en: 'Organic', ru: 'Organic', zh: '有机树' },
    tree_slim: { en: 'Tree Slim', ru: 'Дерево Slim', zh: '苗条树' },
    tree_strong: { en: 'Tree Strong', ru: 'Дерево Strong', zh: '粗壮树' },
    tree_hybrid: { en: 'Tree Hybrid', ru: 'Дерево Hybrid', zh: '混合树' },
  },
  support_interface_pattern: {
    auto: { en: 'Auto', ru: 'Авто', zh: '自动' },
    rectilinear: { en: 'Rectilinear', ru: 'Прямолинейный', zh: '直线' },
    concentric: { en: 'Concentric', ru: 'Концентрический', zh: '同心' },
    rectilinear_interlaced: { en: 'Rectilinear Interlaced', ru: 'Чересстрочный прямолинейный', zh: '交叠的直线' },
    grid: { en: 'Grid', ru: 'Сетка', zh: '网格' },
  },
  dont_filter_internal_bridges: {
    disabled: { en: 'Filter', ru: 'Фильтровать', zh: '过滤' },
    limited: { en: 'Limited filtering', ru: 'Ограниченная фильтрация', zh: '有限保留' },
    nofilter: { en: 'No filtering', ru: 'Без фильтрации', zh: '保留全部' },
  },
  enable_extra_bridge_layer: {
    disabled: { en: 'Disabled', ru: 'Выключено', zh: '禁用' },
    external_bridge_only: { en: 'External bridge only', ru: 'Только внешние мосты', zh: '仅外部桥接' },
    internal_bridge_only: { en: 'Internal bridge only', ru: 'Только внутренние мосты', zh: '仅内部桥接' },
    apply_to_all: { en: 'Apply to all', ru: 'Для всех мостов', zh: '全部应用' },
  },
  print_sequence: {
    'by layer': { en: 'By layer', ru: 'По слоям', zh: '逐层' },
    'by object': { en: 'By object', ru: 'По моделям', zh: '逐件' },
  },
  print_order: {
    default: { en: 'Default', ru: 'По умолчанию', zh: '默认' },
    as_obj_list: { en: 'As object list', ru: 'Как в списке моделей', zh: '按对象列表中的顺序' },
  },
  timelapse_type: {
    '0': { en: 'Traditional', ru: 'Обычный', zh: '传统模式' },
    '1': { en: 'Smooth', ru: 'Плавный', zh: '平滑模式' },
  },
  wall_generator: {
    classic: { en: 'Classic', ru: 'Классический', zh: '经典' },
    arachne: { en: 'Arachne', ru: 'Arachne', zh: 'Arachne' },
  },
  wipe_tower_wall_type: {
    rectangle: { en: 'Rectangle', ru: 'Прямоугольник', zh: '矩形' },
    cone: { en: 'Cone', ru: 'Конус', zh: '锥体' },
    rib: { en: 'Rib', ru: 'Рёбра', zh: '肋条' },
  },
  seam_slope_type: {
    none: { en: 'None', ru: 'Нет', zh: '无' },
    external: { en: 'External', ru: 'Только внешние', zh: '外部' },
    all: { en: 'All', ru: 'Все', zh: '所有' },
  },
};

export const readSettingString = (settings: Record<string, unknown> | undefined, key: string): string => {
  const value = settings?.[key];
  if (typeof value === 'string') {
    return value;
  }
  if (typeof value === 'number') {
    return String(value);
  }
  if (Array.isArray(value) && value.length > 0) {
    return String(value[0] ?? '');
  }
  return '';
};

export const readSettingList = (settings: Record<string, unknown> | undefined, key: string): string[] => {
  const value = settings?.[key];
  if (Array.isArray(value)) {
    return value
      .map((item) => String(item ?? '').trim())
      .filter((item) => item.length > 0);
  }
  if (typeof value === 'string') {
    return value
      .split(',')
      .map((item) => item.trim())
      .filter((item) => item.length > 0);
  }
  return [];
};

export const readSettingBooleanString = (settings: Record<string, unknown> | undefined, key: string): string => {
  const rawValue = settings?.[key];
  const value = Array.isArray(rawValue) ? rawValue[0] : rawValue;
  if (typeof value === 'boolean') {
    return value ? '1' : '0';
  }
  if (typeof value === 'number') {
    return value === 0 ? '0' : '1';
  }
  if (typeof value === 'string') {
    const normalized = value.trim().toLowerCase();
    if (!normalized) {
      return '';
    }
    if (['1', 'true', 'yes'].includes(normalized)) {
      return '1';
    }
    if (['0', 'false', 'no'].includes(normalized)) {
      return '0';
    }
  }
  return '';
};

export const normalizeNumericString = (value: string): string => {
  const trimmed = value.trim();
  if (!trimmed) {
    return '';
  }
  const parsed = Number(trimmed);
  if (!Number.isFinite(parsed)) {
    return '';
  }
  return parsed.toString();
};

export const normalizePercentString = (value: string): string => {
  const trimmed = value.trim().replace('%', '');
  if (!trimmed) {
    return '';
  }
  const parsed = Number(trimmed);
  if (!Number.isFinite(parsed)) {
    return '';
  }
  return `${parsed}%`;
};

const stripPercentSuffix = (value: string): string => value.trim().replace(/%$/, '');

export const normalizeNumericOrPercentString = (value: string): string => {
  const trimmed = value.trim();
  if (!trimmed) {
    return '';
  }
  if (trimmed.endsWith('%')) {
    return normalizePercentString(trimmed);
  }
  return normalizeNumericString(trimmed);
};

const splitStructuredListInput = (value: string): string[] =>
  value
    .split(/\r?\n|,/g)
    .map((item) => item.trim())
    .filter((item) => item.length > 0);

export const readStructuredAdvancedFieldValue = (
  settings: Record<string, unknown> | undefined,
  field: OrcaStructuredFieldDef,
): string => {
  // Orca renames a legacy key on load, so a profile that only has the old name
  // already uses its value.
  const key = settings?.[field.key] === undefined
    ? field.legacyKeys?.find((legacyKey) => settings?.[legacyKey] !== undefined) ?? field.key
    : field.key;
  switch (field.kind) {
    case 'boolean':
      return readSettingBooleanString(settings, key);
    case 'integerList':
    case 'floatList':
    case 'stringList':
      return readSettingList(settings, key).join('\n');
    case 'percent':
      return stripPercentSuffix(readSettingString(settings, key));
    default:
      return readSettingString(settings, key);
  }
};

/**
 * Drops the legacy names of edited fields: Orca renames them on load, so a
 * stale value could override the edit.
 */
export const dropEditedLegacyOrcaKeys = (
  settings: Record<string, unknown>,
  values: Record<string, string>,
  sourceSettings?: Record<string, unknown>,
): void => {
  ORCA_ADVANCED_FIELD_DEFS.forEach((field) => {
    if (!field.legacyKeys) return;
    if ((values[field.key] ?? '') === readStructuredAdvancedFieldValue(sourceSettings, field)) return;
    field.legacyKeys.forEach((legacyKey) => {
      delete settings[legacyKey];
    });
  });
};

export const buildStructuredAdvancedValues = (settings: Record<string, unknown> | undefined): Record<string, string> =>
  ORCA_ADVANCED_FIELD_DEFS.reduce<Record<string, string>>((acc, field) => {
    acc[field.key] = readStructuredAdvancedFieldValue(settings, field);
    return acc;
  }, {});

const normalizeStructuredAdvancedFieldValue = (field: OrcaStructuredFieldDef, rawValue: string): unknown => {
  switch (field.kind) {
    case 'boolean':
      return rawValue;
    case 'integer':
      return normalizeNumericString(rawValue);
    case 'float':
      return normalizeNumericString(rawValue);
    case 'percent':
      return normalizePercentString(rawValue);
    case 'floatOrPercent':
      return normalizeNumericOrPercentString(rawValue);
    case 'enum':
    case 'string':
    case 'multiline':
      return rawValue.trim();
    case 'stringList': {
      const values = splitStructuredListInput(rawValue);
      return values;
    }
    case 'integerList': {
      const values = splitStructuredListInput(rawValue)
        .map((value) => normalizeNumericString(value))
        .filter((value) => value.length > 0)
        .map((value) => Number(value));
      return values;
    }
    case 'floatList': {
      const values = splitStructuredListInput(rawValue)
        .map((value) => normalizeNumericString(value))
        .filter((value) => value.length > 0)
        .map((value) => Number(value));
      return values;
    }
    default:
      return rawValue.trim();
  }
};

export const buildStructuredAdvancedSettings = (
  values: Record<string, string>,
  sourceSettings?: Record<string, unknown>,
): Record<string, unknown> =>
  ORCA_ADVANCED_FIELD_DEFS.reduce<Record<string, unknown>>((acc, field) => {
    const currentUiValue = values[field.key] ?? '';
    const normalized = normalizeStructuredAdvancedFieldValue(field, currentUiValue);
    const originalUiValue = readStructuredAdvancedFieldValue(sourceSettings, field);
    // An untouched value read from a legacy name stays under that name only.
    if (currentUiValue === originalUiValue && sourceSettings?.[field.key] === undefined) {
      return acc;
    }
    applyOrcaStructuredUiSetting(
      acc,
      sourceSettings ?? {},
      field.key,
      currentUiValue,
      originalUiValue,
      normalized,
    );
    // Some Orca strings use an explicit empty value to override an inherited
    // sequence. Do not turn an edited empty override into a missing option.
    if (field.preserveEditedEmptyString && normalized === '' && currentUiValue !== originalUiValue) {
      acc[field.key] = '';
    }
    return acc;
  }, {});
