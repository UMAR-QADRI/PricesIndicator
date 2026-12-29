import { ValidatorFn, Validators } from '@angular/forms';

export const fullName: ValidatorFn = control => {
  const name = String(control.value ?? '').trim();
  return [...name].length <= 100 &&
    /^(?:\p{L}\p{M}*)+(?:[ '\u2019\u2010\u2011-](?:\p{L}\p{M}*)+)*$/u.test(name)
    ? null : { name: true };
};

export const deliveryEmail: ValidatorFn = control => {
  const value = String(control.value ?? '');
  const domain = value.split('@')[1] ?? '';
  const suffix = domain.split('.').pop() ?? '';
  return Validators.email(control) || !domain.includes('.') ||
    !/^(?:[a-z]{2,63}|xn--[a-z0-9-]+)$/i.test(suffix) || /^\d+gmail\.com$/i.test(domain)
    ? { email: true } : null;
};

export const bcryptLength: ValidatorFn = control =>
  new TextEncoder().encode(control.value ?? '').length <= 72 ? null : { passwordBytes: true };
