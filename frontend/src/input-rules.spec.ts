import { FormControl } from '@angular/forms';
import { fullName, deliveryEmail, bcryptLength } from './input-rules';

describe('Identity input', () => {
  it('supports international names', () => {
    for (const name of ["O'Connor", ' Mary-Jane ', '李 雷', 'José', 'عمر']) {
      expect(fullName(new FormControl(name))).toBeNull();
    }
  });
  it('rejects numbers and missing name parts', () => {
    for (const name of ['123456', '123 Umar', ' ', '-Ali', 'A-']) {
      expect(fullName(new FormControl(name))).toBeTruthy();
    }
  });
  it('checks the domain without banning numeric labels', () => {
    for (const email of ['abc@1212gmail.com', 'abc@gmail', 'a@b..com', 'a@b.123']) {
      expect(deliveryEmail(new FormControl(email))).toBeTruthy();
    }
    for (const email of ['user123@gmail.com', 'a@123.example.com', 'a@3m.com']) {
      expect(deliveryEmail(new FormControl(email))).toBeNull();
    }
  });
  it('counts bytes for bcrypt', () => {
    expect(bcryptLength(new FormControl('é'.repeat(37)))).toBeTruthy();
  });
});
