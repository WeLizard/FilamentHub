import { useEffect } from 'react';
import { loadRecaptchaScript } from '../utils/recaptcha';

interface RecaptchaProps {
  /** action label для reCAPTCHA analytics (по умолчанию "register") */
  action?: string;
}

export const Recaptcha: React.FC<RecaptchaProps> = () => {
  useEffect(() => {
    void loadRecaptchaScript();
  }, []);

  // reCAPTCHA v3 невидима — ничего не рендерим
  return null;
};
