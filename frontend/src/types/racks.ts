export interface SiteNode {
  id: number
  name: string
  code: string | null
  description: string | null
  room_count: number
  rack_count: number
}

export interface Room {
  id: number
  site_id: number
  name: string
  code: string | null
  description: string | null
  site_name: string | null
  rack_count: number
}

export interface Rack {
  id: number
  room_id: number
  name: string
  code: string | null
  total_u: number
  width_mm: number | null
  depth_mm: number | null
  max_weight_kg: number | null
  notes: string | null
  room_name: string | null
  site_id: number | null
  site_name: string | null
  installed_u: number
  free_u: number
  utilization: number
  device_count: number
}

export interface RackUnit {
  id: number
  rack_id: number
  position: number
  front_occupied: boolean
  rear_occupied: boolean
  device_id: number | null
  device_name: string | null
  installation_id: number | null
}

export interface RackView {
  rack: Rack
  units: RackUnit[]
}

export interface Installation {
  id: number
  device_id: number
  rack_id: number
  start_u: number
  height_u: number
  face: string
  power_feed: string | null
  notes: string | null
  device_name: string | null
  device_ip: string | null
  device_type: string | null
  icon_path: string | null
}

export interface PowerConnection {
  id: number
  device_id: number
  power_unit_id: number
  port_no: string | null
  feed: string
  device_name: string | null
}

export interface PowerUnit {
  id: number
  rack_id: number
  name: string
  feed: string
  position_u: number | null
  rated_watts: number | null
  notes: string | null
  connections: PowerConnection[]
}

export interface DeleteCheck {
  can_delete: boolean
  reasons: string[]
}
