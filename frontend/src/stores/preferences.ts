import { ref } from 'vue'
import { defineStore } from 'pinia'

import {
  completeOnboarding as apiCompleteOnboarding,
  fetchPreferences,
  fetchTaxonomy,
  updatePreferences,
  type OnboardingCompleteResult,
  type PreferencesData,
  type PreferencesUpdate,
  type Taxonomy,
} from '../api/preferences'

export const usePreferencesStore = defineStore('preferences', () => {
  const taxonomy = ref<Taxonomy | null>(null)
  const preferences = ref<PreferencesData | null>(null)
  const loading = ref(false)
  const saving = ref(false)
  const loaded = ref(false)

  async function load(force = false): Promise<void> {
    if (loaded.value && !force && taxonomy.value && preferences.value) {
      return
    }
    loading.value = true
    try {
      const [taxonomyData, preferencesData] = await Promise.all([
        fetchTaxonomy(),
        fetchPreferences(),
      ])
      taxonomy.value = taxonomyData
      preferences.value = preferencesData
      loaded.value = true
    } finally {
      loading.value = false
    }
  }

  async function save(payload: PreferencesUpdate): Promise<PreferencesData> {
    saving.value = true
    try {
      const updated = await updatePreferences(payload)
      preferences.value = updated
      loaded.value = true
      return updated
    } finally {
      saving.value = false
    }
  }

  async function completeOnboarding(): Promise<OnboardingCompleteResult> {
    saving.value = true
    try {
      return await apiCompleteOnboarding()
    } finally {
      saving.value = false
    }
  }

  function reset(): void {
    taxonomy.value = null
    preferences.value = null
    loaded.value = false
  }

  return {
    taxonomy,
    preferences,
    loading,
    saving,
    loaded,
    load,
    save,
    completeOnboarding,
    reset,
  }
})
