import {createContext} from 'preact';
import {IconChevronRight,IconTrash} from '@tabler/icons-preact';

export const ProfileNavigation=createContext(null);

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
