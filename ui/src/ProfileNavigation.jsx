import {createContext} from 'preact';
import {IconChevronRight,IconTrash} from '@tabler/icons-preact';

export const ProfileNavigation=createContext(null);

export function ProfileMotionTabs({workLabel='Cięcie',travel,onChange}) {
  return <div role="group" aria-label="Ustawienia przejazdu" class="cut-page-select">
    <button type="button" aria-pressed={!travel} onClick={()=>onChange(false)}>{workLabel}</button>
    <button type="button" aria-pressed={travel} onClick={()=>onChange(true)}>Przejazdy</button>
  </div>;
}

export function ProfileNameField({deleteButton,...input}) {
  return <div class="profile-identity">
    <label for={input.id}>Nazwa profilu</label>
    <div class="profile-identity-row">
      <input autoComplete="off" {...input}/>
      {deleteButton}
    </div>
  </div>;
}

export function ProfileFormActions({onCancel,cancelDisabled,disabled,saving,readonly=false}) {
  return <div class="profile-form-actions">
    {onCancel&&<button type="button" disabled={cancelDisabled} onClick={onCancel}>Anuluj</button>}
    <button class="primary" type="submit" disabled={disabled}>
      {readonly?'Przejdź do testu':saving?'Zapisywanie…':'Zapisz profil'}
    </button>
  </div>;
}

export function ProfileDeleteButton({disabled,onClick}) {
  return <button type="button" class="profile-delete-trigger" aria-haspopup="dialog" disabled={disabled} onClick={onClick}>
    <IconTrash size={17} aria-hidden="true"/>Usuń profil
  </button>;
}

export function ProfilePageRow({label,summary,icon:Icon,disabled,onClick}) {
  return <button type="button" class="profile-page-row" disabled={disabled} onClick={onClick}>
    {Icon&&<span class="profile-row-icon"><Icon size={24} aria-hidden="true"/></span>}
    <span class="profile-row-copy"><strong>{label}</strong>{summary&&<small>{summary}</small>}</span>
    <IconChevronRight size={20} aria-hidden="true"/>
  </button>;
}
