import type { UserPublic } from './auth'
import { apiRequest } from './client'

export interface RegionOption {
  key: string
  label: string
  description?: string
}

export interface CategoryOption {
  id: number
  code: string
  name_zh: string
  is_legacy: boolean
  sort_order: number
}

export interface ContentTypeOption {
  key: string
  label: string
}

export interface Taxonomy {
  regions: RegionOption[]
  categories: CategoryOption[]
  content_types: ContentTypeOption[]
}

export interface FollowTarget {
  target_type: 'region' | 'category' | 'person' | 'topic'
  target_key: string
}

export interface BlockTarget {
  target_type: 'category' | 'entity' | 'keyword'
  target_key: string
}

export interface PreferencesData {
  timezone: string
  slot_morning_enabled: boolean
  slot_noon_enabled: boolean
  slot_evening_enabled: boolean
  slot_morning: string
  slot_noon: string
  slot_evening: string
  dnd_start: string
  dnd_end: string
  silent_on_empty: boolean
  only_followed_mode: boolean
  show_preview_in_push: boolean
  fallback_email_enabled: boolean
  primary_channel: 'web_push' | 'email' | 'inbox_only'
  font_size_step: number
  ui_lang: 'zh-CN' | 'zh-TW' | 'en'
  version: number
  preference_version?: number
  follows: FollowTarget[]
  blocks: BlockTarget[]
}

export interface PreferencesUpdate {
  timezone?: string
  slot_morning_enabled?: boolean
  slot_noon_enabled?: boolean
  slot_evening_enabled?: boolean
  slot_morning?: string
  slot_noon?: string
  slot_evening?: string
  dnd_start?: string
  dnd_end?: string
  silent_on_empty?: boolean
  only_followed_mode?: boolean
  show_preview_in_push?: boolean
  fallback_email_enabled?: boolean
  primary_channel?: 'web_push' | 'email' | 'inbox_only'
  font_size_step?: number
  ui_lang?: 'zh-CN' | 'zh-TW' | 'en'
  follows?: FollowTarget[]
  blocks?: BlockTarget[]
}

export interface OnboardingCompleteResult {
  onboarding_completed: boolean
  user: UserPublic
}

export function fetchTaxonomy(): Promise<Taxonomy> {
  return apiRequest<Taxonomy>('/meta/taxonomy')
}

export function fetchPreferences(): Promise<PreferencesData> {
  return apiRequest<PreferencesData>('/me/preferences')
}

export function updatePreferences(payload: PreferencesUpdate): Promise<PreferencesData> {
  return apiRequest<PreferencesData>('/me/preferences', {
    method: 'PUT',
    body: payload,
  })
}

export function completeOnboarding(): Promise<OnboardingCompleteResult> {
  return apiRequest<OnboardingCompleteResult>('/me/onboarding/complete', {
    method: 'POST',
    body: {},
  })
}
