/** Step-by-step import into Odoo (SaaS). Menus follow Odoo's documented import screen; anything
 *  not yet checked against the user's own database is marked "à vérifier". */
export default function OdooGuide() {
  return (
    <article className="guide">
      <div className="inbox-head">
        <h2>Procédure d’import dans Odoo</h2>
        <a href="#/export">← Retour à l’export</a>
      </div>
      <p className="card muted small" role="note">
        Les noms de colonnes des fichiers sont <strong>provisoires</strong> tant qu’ils n’ont pas été comparés à une
        exportation de ta propre base Odoo. Les menus ci-dessous suivent la documentation Odoo : si un libellé
        diffère dans ta version, c’est elle qui fait foi (« à vérifier »).
      </p>

      <ol className="guide-steps">
        <li>
          <h3>1. Préparer les comptes et les taxes</h3>
          <p>
            Dans Odoo, ouvre la comptabilité et vérifie que le plan comptable luxembourgeois contient les comptes dont
            tu as besoin, et que les taxes d’achat existent (17 %, 14 %, 8 %, 3 %, 0 %, autoliquidation…).
          </p>
          <p>
            Reviens dans Justif, écran <a href="#/export">Export</a>, section « Correspondances Odoo » : recopie
            exactement le nom du journal des achats, le compte de chaque catégorie et le nom de la taxe de chaque taux.
            Une case vide reste vide dans le fichier.
          </p>
        </li>
        <li>
          <h3>2. Exporter depuis Justif</h3>
          <p>
            Choisis la période, contrôle l’aperçu (totaux, anomalies), corrige les documents signalés puis clique sur
            « Exporter (ZIP) ». Décompresse le ZIP.
          </p>
        </li>
        <li>
          <h3>3. Importer les fournisseurs</h3>
          <p>
            Ouvre la liste des contacts (ou fournisseurs), menu Actions ⚙ (ou le bouton d’import de la liste) →
            « Importer des enregistrements », charge <code>1_fournisseurs.csv</code>. Clique sur « Tester » : Odoo
            vérifie le fichier sans rien créer. Corrige s’il y a des erreurs, puis « Importer ».
          </p>
          <p className="muted small">
            La colonne <code>id</code> est un identifiant stable : réimporter le même fichier met à jour les
            fournisseurs au lieu de les dupliquer.
          </p>
        </li>
        <li>
          <h3>4. Tester avec 5 factures</h3>
          <p>
            Avant tout, crée un export de 5 factures seulement (période courte, ou garde les 5 premières lignes du
            fichier). Importe <code>2_factures_fournisseurs.csv</code> depuis la liste des factures fournisseurs
            (Actions ⚙ → « Importer des enregistrements »), « Tester », puis « Importer ». Ouvre les factures créées et
            compare avec le récapitulatif : fournisseur, date, numéro, lignes, taxes, totaux.
          </p>
        </li>
        <li>
          <h3>5. Importer toutes les factures</h3>
          <p>
            Si le test est bon, importe l’ensemble. Une facture à plusieurs taux de TVA occupe plusieurs lignes :
            seule la première ligne porte les informations de la facture, c’est voulu.
          </p>
        </li>
        <li>
          <h3>6. Joindre les PDF</h3>
          <p>
            Avec ton offre Odoo actuelle, l’import par fichier ne joint pas les PDF aux factures. Les pièces sont dans
            le dossier <code>pieces/</code> du ZIP, nommées <code>date_fournisseur_numéro</code> : ouvre chaque facture
            et glisse le fichier correspondant dans le chatter (ou le bouton pièce jointe). Le fichier{' '}
            <code>recapitulatif.csv</code> indique le nom du fichier de chaque facture.
          </p>
        </li>
        <li>
          <h3>7. Contrôler les totaux</h3>
          <p>
            Compare les totaux HT, TVA et TTC de <code>resume.txt</code> avec ceux d’Odoo pour la même période
            (rapport de TVA ou liste des factures filtrée sur la période). Les documents sans détail de TVA sont
            comptés en TTC seulement : leur TVA est à saisir à la main.
          </p>
        </li>
        <li>
          <h3>8. Corriger et réimporter</h3>
          <p>
            Corrige le document dans Justif, relance l’export en cochant « Inclure les documents déjà exportés », puis
            réimporte le fichier : grâce aux identifiants stables, Odoo met à jour les factures existantes. Une
            facture déjà comptabilisée (validée) dans Odoo ne se met pas à jour : remets-la d’abord en brouillon.
          </p>
        </li>
      </ol>
    </article>
  )
}
