import { apiRequest } from './client'

export interface AdminInvite {
  id: number
  code_prefix: string
  note: string | null
  status: 'active' | 'redeemed' | 'revoked' | 'expired'
  expires_at: string
  created_by_user_id: number | null
  redeemed_at: string | null
  redeemed_by_user_id: number | null
  code?: string
}

export interface AdminInviteList {
  items: AdminInvite[]
  count: number
}

export interface AdminInviteCreateResult {
  invite: AdminInvite
  message: string
}

export interface AdminInviteRevokeResult {
  revoked: boolean
  invite: AdminInvite
}

export function fetchInvites(): Promise<AdminInviteList> {
  return apiRequest<AdminInviteList>('/admin/invites')
}

export function createInvite(note: string | null): Promise<AdminInviteCreateResult> {
  return apiRequest<AdminInviteCreateResult>('/admin/invites', {
    method: 'POST',
    body: { note: note?.trim() || null },
  })
}

export function revokeInvite(id: number): Promise<AdminInviteRevokeResult> {
  return apiRequest<AdminInviteRevokeResult>(`/admin/invites/${id}`, {
    method: 'DELETE',
  })
}
