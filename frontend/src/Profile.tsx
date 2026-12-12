import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { type MailSender, type Profile, account, api } from './api.ts'
import { formatDate } from './route.ts'

const ROLES: Record<string, string> = { owner: 'Propriétaire', member: 'Membre', accountant: 'Comptable' }
const MIN_PASSWORD = 12

/** My account: password, signed-in devices, and for the owner the company details. */
export default function ProfilePage() {
  const profile = useQuery({ queryKey: ['profile'], queryFn: account.profile })
  const mail = useQuery({ queryKey: ['mail-info'], queryFn: api.mailInfo })
  if (profile.isPending) return <p className="muted">Chargement…</p>
  if (profile.error) return <p className="error">{profile.error.message}</p>
  const p = profile.data
  return (
    <div className="profile">
      <h2>Mon compte</h2>
      <section className="card group">
        <h3>Identité</h3>
        <dl className="facts">
          <dt>E-mail de connexion</dt>
          <dd>{p.email}</dd>
          <dt>Rôle</dt>
          <dd>{ROLES[p.role] ?? p.role}</dd>
          <dt>Compte créé le</dt>
          <dd>{formatDate(p.created_at.slice(0, 10))}</dd>
          {mail.data?.address && (
            <>
              <dt>Adresse de transfert des justificatifs</dt>
              <dd>{mail.data.address}</dd>
            </>
          )}
        </dl>
      </section>
      <PasswordForm />
      <Sessions profile={p} />
      <Organization profile={p} />
      <MailSenders owner={p.role === 'owner'} />
    </div>
  )
}

function PasswordForm() {
  const queryClient = useQueryClient()
  const [current, setCurrent] = useState('')
  const [next, setNext] = useState('')
  const [confirm, setConfirm] = useState('')
  const [show, setShow] = useState(false)
  const [done, setDone] = useState(false)
  const save = useMutation({
    mutationFn: () => account.changePassword(current, next),
    onSuccess: (p) => {
      queryClient.setQueryData(['profile'], p)
      setCurrent('')
      setNext('')
      setConfirm('')
      setDone(true)
    },
  })
  const tooShort = next.length > 0 && next.length < MIN_PASSWORD
  const mismatch = confirm.length > 0 && confirm !== next
  const ready = current && next.length >= MIN_PASSWORD && confirm === next
  const type = show ? 'text' : 'password'
  return (
    <section className="card group">
      <h3>Mot de passe</h3>
      <form
        className="password-form"
        onSubmit={(e) => {
          e.preventDefault()
          setDone(false)
          if (ready) save.mutate()
        }}
      >
        <div className="field">
          <label htmlFor="pw-current">Mot de passe actuel</label>
          <input
            id="pw-current"
            type={type}
            autoComplete="current-password"
            value={current}
            onChange={(e) => setCurrent(e.target.value)}
          />
        </div>
        <div className="field">
          <label htmlFor="pw-new">Nouveau mot de passe</label>
          <input
            id="pw-new"
            type={type}
            autoComplete="new-password"
            value={next}
            aria-describedby="pw-new-hint"
            aria-invalid={tooShort}
            onChange={(e) => setNext(e.target.value)}
          />
          <span id="pw-new-hint" className={tooShort ? 'error small' : 'muted small'}>
            Au moins {MIN_PASSWORD} caractères
            {next.length > 0 && ` (${next.length})`}. Une phrase de plusieurs mots est plus facile à retenir.
          </span>
        </div>
        <div className="field">
          <label htmlFor="pw-confirm">Confirmer le nouveau mot de passe</label>
          <input
            id="pw-confirm"
            type={type}
            autoComplete="new-password"
            value={confirm}
            aria-invalid={mismatch}
            onChange={(e) => setConfirm(e.target.value)}
          />
          {mismatch && <span className="error small">Les deux mots de passe ne correspondent pas.</span>}
        </div>
        <label className="check">
          <input type="checkbox" checked={show} onChange={(e) => setShow(e.target.checked)} /> Afficher les mots de
          passe
        </label>
        {save.error && (
          <p className="error" role="alert">
            {save.error.message}
          </p>
        )}
        {done && (
          <p className="ok" role="status">
            Mot de passe changé. Tes autres appareils ont été déconnectés.
          </p>
        )}
        <div className="actions">
          <button type="submit" disabled={!ready || save.isPending}>
            Changer le mot de passe
          </button>
        </div>
      </form>
    </section>
  )
}

function Sessions({ profile }: { profile: Profile }) {
  const queryClient = useQueryClient()
  const close = useMutation({
    mutationFn: account.closeOtherSessions,
    onSuccess: (p) => queryClient.setQueryData(['profile'], p),
  })
  const n = profile.other_sessions
  return (
    <section className="card group">
      <h3>Appareils connectés</h3>
      <p>
        {n === 0
          ? 'Tu n’es connecté que sur cet appareil.'
          : `Connecté ici et sur ${n} autre${n > 1 ? 's' : ''} navigateur${n > 1 ? 's' : ''} ou appareil${n > 1 ? 's' : ''}.`}
      </p>
      {n > 0 && (
        <button type="button" className="secondary" disabled={close.isPending} onClick={() => close.mutate()}>
          Déconnecter les autres appareils
        </button>
      )}
    </section>
  )
}

function Organization({ profile }: { profile: Profile }) {
  const queryClient = useQueryClient()
  const [name, setName] = useState(profile.organization_name)
  const [vat, setVat] = useState(profile.organization_vat ?? '')
  const [saved, setSaved] = useState(false)
  const owner = profile.role === 'owner'
  const save = useMutation({
    mutationFn: () => account.updateOrganization(name, vat || null),
    onSuccess: (p) => {
      queryClient.setQueryData(['profile'], p)
      void queryClient.invalidateQueries({ queryKey: ['me'] })
      setVat(p.organization_vat ?? '')
      setSaved(true)
    },
  })
  return (
    <section className="card group">
      <h3>Société</h3>
      <form
        className="password-form"
        onSubmit={(e) => {
          e.preventDefault()
          setSaved(false)
          save.mutate()
        }}
      >
        <div className="field">
          <label htmlFor="org-name">Nom</label>
          <input id="org-name" required disabled={!owner} value={name} onChange={(e) => setName(e.target.value)} />
        </div>
        <div className="field">
          <label htmlFor="org-vat">N° de TVA</label>
          <input
            id="org-vat"
            disabled={!owner}
            placeholder="LU…"
            value={vat}
            onChange={(e) => setVat(e.target.value)}
          />
          <span className="muted small">Évite de prendre ton propre n° de TVA pour celui du fournisseur quand il figure sur une facture.</span>
        </div>
        {save.error && (
          <p className="error" role="alert">
            {save.error.message}
          </p>
        )}
        {saved && (
          <p className="ok" role="status">
            Enregistré.
          </p>
        )}
        {owner ? (
          <div className="actions">
            <button type="submit" disabled={save.isPending}>
              Enregistrer
            </button>
          </div>
        ) : (
          <p className="muted small">Seul le propriétaire du compte peut modifier ces informations.</p>
        )}
      </form>
      <h4>Membres</h4>
      <ul className="members">
        {profile.members.map((m) => (
          <li key={m.email}>
            {m.email} <span className="muted small">· {ROLES[m.role] ?? m.role}</span>
          </li>
        ))}
      </ul>
    </section>
  )
}

/** Addresses whose forwarded documents are accepted (the owner manages them). */
function MailSenders({ owner }: { owner: boolean }) {
  const queryClient = useQueryClient()
  const [address, setAddress] = useState('')
  const senders = useQuery({ queryKey: ['mail-senders'], queryFn: api.mailSenders })
  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: ['mail-senders'] })
    void queryClient.invalidateQueries({ queryKey: ['mail-info'] })
  }
  const add = useMutation({
    mutationFn: () => api.addMailSender(address.trim()),
    onSuccess: () => {
      setAddress('')
      refresh()
    },
  })
  const remove = useMutation({ mutationFn: (id: number) => api.removeMailSender(id), onSuccess: refresh })
  const list: MailSender[] = senders.data ?? []
  return (
    <section className="card group">
      <h3>Expéditeurs acceptés</h3>
      <p className="muted small">
        Les justificatifs transférés depuis ces adresses arrivent dans l’Inbox, comme ceux envoyés depuis ton adresse de
        connexion.
      </p>
      {senders.error && <p className="error">{senders.error.message}</p>}
      <ul className="members">
        {list.map((s) => (
          <li key={s.id}>
            {s.address}
            {owner && (
              <button
                type="button"
                className="secondary small"
                disabled={remove.isPending}
                aria-label={`Retirer ${s.address}`}
                onClick={() => remove.mutate(s.id)}
              >
                Retirer
              </button>
            )}
          </li>
        ))}
        {!senders.isPending && list.length === 0 && <li className="muted">Aucune adresse ajoutée.</li>}
      </ul>
      {(add.error || remove.error) && (
        <p className="error" role="alert">
          {(add.error ?? remove.error)?.message}
        </p>
      )}
      {owner ? (
        <form
          className="password-form"
          onSubmit={(e) => {
            e.preventDefault()
            if (address.trim()) add.mutate()
          }}
        >
          <div className="field">
            <label htmlFor="sender-address">Adresse à accepter</label>
            <input
              id="sender-address"
              type="email"
              placeholder="perso@exemple.lu"
              value={address}
              onChange={(e) => setAddress(e.target.value)}
            />
          </div>
          <div className="actions">
            <button type="submit" disabled={!address.trim() || add.isPending}>
              Ajouter
            </button>
          </div>
        </form>
      ) : (
        <p className="muted small">Seul le propriétaire du compte peut modifier cette liste.</p>
      )}
    </section>
  )
}
