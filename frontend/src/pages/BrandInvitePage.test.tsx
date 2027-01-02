import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { BrandInvitePage } from './BrandInvitePage';

const { auth, invites } = vi.hoisted(() => ({
  auth: { user: null as { id: number } | null, register: vi.fn(), refreshUser: vi.fn() },
  invites: { getByToken: vi.fn(), accept: vi.fn() },
}));

vi.mock('react-i18next', () => {
  const t = (key: string) => key;
  return { useTranslation: () => ({ t, i18n: { language: 'en' } }) };
});
vi.mock('../contexts/AuthContext', () => ({ useAuth: () => auth }));
vi.mock('../api/client', () => ({
  brandInvitesAPI: invites,
  authAPI: {
    getLegalRequirements: vi.fn().mockResolvedValue({ legal_pack: 'default' }),
    getAuthMethods: vi.fn().mockResolvedValue({ oauth_providers: [], registration_captcha: 'disabled' }),
  },
}));
vi.mock('../components/SEOHead', () => ({ SEOHead: () => null }));
vi.mock('../components/Captcha', () => ({ Recaptcha: () => null }));
vi.mock('../components/ForgotPasswordModal', () => ({ ForgotPasswordModal: () => null }));

const page = () => (
  <MemoryRouter initialEntries={['/brand-invite/mail-token']}>
    <Routes>
      <Route path="/brand-invite/:token" element={<BrandInvitePage />} />
      <Route path="/profile" element={<div>profile</div>} />
    </Routes>
  </MemoryRouter>
);

const preview = { valid: true, purpose: 'platform', brand_name: 'Test Brand', can_verify_registration: true };

describe('BrandInvitePage', () => {
  beforeEach(() => {
    auth.user = null;
    auth.register.mockReset();
    invites.accept.mockReset();
    invites.getByToken.mockReset().mockResolvedValue(preview);
  });

  it.each(['sent', 'offline', 'malformed'])('passes the link to signup after a %s preview', async (state) => {
    if (state === 'offline') invites.getByToken.mockRejectedValueOnce(new Error('offline'));
    if (state === 'malformed') invites.getByToken.mockResolvedValueOnce('<html>');
    const view = render(page());
    const open = await screen.findByText('brandInvite.loginCta');
    expect(screen.queryByText('brandInvite.invalidTitle')).toBeNull();
    expect(Boolean(screen.queryByText('brandInvite.registrationVerified'))).toBe(state === 'sent');
    fireEvent.click(open);
    expect(screen.getByText('brandInvite.registrationEmail')).toBeInTheDocument();
    expect(screen.queryByText('authModal.corporate_email_tip')).toBeNull();
    for (const [field, value] of Object.entries({
      email: 'recipient@example.com', username: 'recipient',
      password: 'TestPassword42', confirm_password: 'TestPassword42',
    })) {
      fireEvent.change(screen.getByLabelText('authModal.label_' + field), { target: { value } });
    }
    for (const box of screen.getAllByRole('checkbox')) fireEvent.click(box);
    const submit = screen.getByText('authModal.register_button').closest('button');
    await waitFor(() => expect(submit).toBeEnabled());
    fireEvent.click(submit!);
    await waitFor(() => expect(auth.register).toHaveBeenCalledWith(expect.objectContaining({
      email: 'recipient@example.com', brand_invite_token: 'mail-token', role: 'user',
    })));

    auth.user = { id: 5 };
    view.rerender(page());
    const accept = await screen.findByText('brandInvite.continueApplication');
    expect(invites.getByToken).toHaveBeenCalledTimes(2);
    expect(invites.accept).not.toHaveBeenCalled();
    fireEvent.click(accept);
    expect(await screen.findByText('profile')).toBeInTheDocument();
    expect(invites.accept).toHaveBeenCalledWith('mail-token');
  });

  it('respects a definitive rejection from the server', async () => {
    invites.getByToken.mockResolvedValueOnce({ valid: false, reason: 'ERR_BRAND_INVITE_INVALID' });
    render(page());
    expect(await screen.findByText('brandInvite.invalidTitle')).toBeInTheDocument();
    expect(screen.queryByText('brandInvite.loginCta')).toBeNull();
  });
});
