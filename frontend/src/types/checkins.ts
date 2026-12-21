export type CheckinFrequency = 'daily' | 'weekly' | 'monthly'

export interface PeriodicTask {
  id: number
  name: string
  description: string | null
  frequency: CheckinFrequency
  weekdays: number[]
  month_day: number | null
  start_date: string
  end_date: string | null
  enabled: boolean
  created_by_id: number | null
  created_at: string | null
  updated_at: string | null
  due_today: boolean
  checked_today: boolean
}

export interface PeriodicTaskPayload {
  name: string
  description?: string | null
  frequency: CheckinFrequency
  weekdays?: number[]
  month_day?: number | null
  start_date?: string
  end_date?: string | null
  enabled?: boolean
}

export interface PeriodicCheckin {
  id: number
  task_id: number
  checkin_date: string
  checked_by_id: number | null
  note: string | null
  created_at: string | null
}

export interface CheckinCalendarDay {
  date: string
  expected: boolean
  expected_count: number
  checked_count: number
  missed: boolean
  future: boolean
  task_ids: number[]
  checked_task_ids: number[]
}

export interface CheckinCalendar {
  start_date: string
  end_date: string
  today: string
  task_id: number | null
  total_expected: number
  total_checked: number
  total_missed: number
  days: CheckinCalendarDay[]
}
