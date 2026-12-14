import { Lock } from 'lucide-react';

/**
 * The profile choice of the sign-in view. Sujuvast 1.0 offers only the alias profile; the
 * business profile is locked until 2.0. The choice is display only: it is outside the sign-in
 * form, it is never sent to the server and it grants no access. The server decides the profile.
 */
export function LoginProfileSelect() {
  return (
    <fieldset className="login-profile">
      <legend className="login-profile__title">Valitse käyttäjäprofiili</legend>
      <div className="login-profile__options">
        <label className="login-profile__option">
          <input type="radio" name="login-profile" value="alias" defaultChecked />
          <span className="login-profile__name">Alias</span>
        </label>
        <label className="login-profile__option login-profile__option--locked">
          <input type="radio" name="login-profile" value="business" disabled />
          <span className="login-profile__name">
            Business
            <Lock className="login-profile__lock" aria-hidden="true" />
          </span>
          <span className="login-profile__note">Julkaistaan 2.0-versiossa</span>
        </label>
      </div>
    </fieldset>
  );
}
