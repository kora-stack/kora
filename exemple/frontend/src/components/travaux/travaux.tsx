"use client";

import { useState } from "react";

import { Liste, useFenetres } from "@/components/liste";
import { Alerte } from "@/components/ui/alerte";
import { Button, buttonVariants } from "@/components/ui/button";
import { Confirmation, Fenetre } from "@/components/ui/fenetre";
import { useGeste } from "@/components/ui/geste";
import type { MessageLu, TravailSuivi, Vue } from "@/contrats/travaux";
import { envoyer, lire } from "@/lib/api";
import { montrerMoment } from "@/lib/champs";

/** Ce que la page peut montrer, dans l'ordre des boutons. */
const VUES: readonly { vue: Vue; titre: string; vide: string }[] = [
  { vue: "a_decider", titre: "À décider", vide: "Rien n'attend votre décision." },
  { vue: "a_venir", titre: "À venir", vide: "Aucun travail n'est prévu." },
  { vue: "termines", titre: "Terminés", vide: "Aucun travail terminé ces derniers jours." },
];

/**
 * Raconte où en est un travail.
 *
 * @param travail - Le travail.
 * @param maintenant - L'heure qu'il est. À ne donner que dans un test.
 * @returns Une phrase ou deux.
 * @example
 * ```ts
 * raconter(travail); // "Arrêté hier à 7 h 12, après 6 essais."
 * ```
 */
export function raconter(travail: TravailSuivi, maintenant = new Date()): string {
  const { etat, essais, essais_permis: permis } = travail;
  const quand = (moment: string) => montrerMoment(moment, maintenant);
  const prevu = quand(travail.a_faire_le);
  const fini = travail.fini_le ? ` ${quand(travail.fini_le)}` : "";
  const sur = permis === null ? "" : ` sur ${String(permis)}`;
  switch (etat) {
    case "retard":
      return `Prévu ${prevu}, et pas commencé à temps. Faut-il encore le faire ?`;
    case "echec":
      if (essais === 0) return `Arrêté${fini}.`;
      return `Arrêté${fini}, après ${String(essais)} essai${essais > 1 ? "s" : ""}.`;
    case "en_cours":
      return `En cours, essai ${String(essais)}${sur}.`;
    case "attente":
      if (essais > 0) return `Nouvel essai ${prevu}, le ${String(essais + 1)}e${sur}.`;
      return new Date(travail.a_faire_le) > maintenant ? `Prévu ${prevu}.` : "Va commencer.";
    case "fini":
      return `Fait${fini}.`;
    case "abandonne":
      return `Abandonné${fini}.`;
  }
}

/**
 * Travaux de fond : ce qui attend une décision, ce qui est prévu et ce qui est fini.
 *
 * À placer sous `Connecte`, pour qui a le droit « travaux.suivre ».
 *
 * @returns Le choix de la vue, et la liste.
 */
export function Travaux() {
  const [vue, setVue] = useState<Vue>("a_decider");
  const { ouverte, ouvrir, fermer, retirer, liste } = useFenetres<TravailSuivi>();
  const aAbandonner = ouverte?.genre === "suppression" ? ouverte.element : undefined;
  return (
    <div className="flex flex-col gap-4">
      <div role="group" aria-label="Travaux à montrer" className="flex flex-wrap gap-2">
        {VUES.map(({ vue: choix, titre }) => (
          <Button
            key={choix}
            variant={choix === vue ? "default" : "outline"}
            size="sm"
            aria-pressed={choix === vue}
            onClick={() => {
              setVue(choix);
              // Le compte rendu d'un geste fait dans l'autre vue n'a plus lieu d'être.
              fermer("");
            }}
          >
            {titre}
          </Button>
        ))}
      </div>
      {VUES.filter((choix) => choix.vue === vue).map(({ titre, vide }) => (
        <Liste<TravailSuivi>
          key={vue}
          nom={vue}
          adresse={`/api/travaux?voir=${vue}`}
          titre={titre}
          vide={vide}
          unite={["travail", "travaux"]}
          {...liste}
        >
          {(travail) => (
            <LigneDeTravail
              key={travail.id}
              travail={travail}
              relancer={async () => {
                await envoyer("POST", `/api/travaux/${travail.id}/relance`);
                retirer(`« ${travail.titre} » est relancé.`);
              }}
              abandonner={() => {
                ouvrir({ genre: "suppression", element: travail });
              }}
            />
          )}
        </Liste>
      ))}
      {aAbandonner && (
        <Confirmation
          titre={`Abandonner « ${aAbandonner.titre} » ?`}
          bouton="Abandonner"
          confirmer={async () => {
            await envoyer("POST", `/api/travaux/${aAbandonner.id}/abandon`);
            retirer(`« ${aAbandonner.titre} » est abandonné.`);
          }}
          fermer={() => {
            fermer();
          }}
        >
          Ce travail ne se fera pas. Il ne pourra plus être relancé.
        </Confirmation>
      )}
    </div>
  );
}

/**
 * Un travail, avec les décisions qu'il attend.
 *
 * @param props - Propriétés de la ligne.
 * @param props.travail - Le travail.
 * @param props.relancer - Le remet dans la file.
 * @param props.abandonner - Demande à y renoncer.
 * @returns La ligne.
 */
function LigneDeTravail({
  travail,
  relancer,
  abandonner,
}: {
  travail: TravailSuivi;
  relancer: () => Promise<void>;
  abandonner: () => void;
}) {
  const { faire, erreur, occupe } = useGeste();
  const [message, setMessage] = useState<MessageLu>();
  const { titre, etat } = travail;
  const aDecider = etat === "echec" || etat === "retard";
  // L'application ne sait plus faire ce travail : le relancer serait refusé.
  const connu = travail.essais_permis !== null;
  // Après une erreur, il recommence seul, parfois six heures plus tard.
  const recommence = etat === "attente" && travail.erreur !== null;
  const geste = recommence ? "Essayer maintenant" : etat === "retard" ? "Le faire" : "Relancer";
  return (
    <li className="flex flex-col gap-3 px-4 py-3 text-sm">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex min-w-0 flex-1 basis-56 flex-col gap-1 wrap-anywhere">
          <span className="font-medium">{titre}</span>
          <span>{raconter(travail)}</span>
          {travail.erreur && <span className="text-destructive">{travail.erreur}</span>}
          <span className="text-xs text-muted-foreground">
            {travail.regulier
              ? "Revient de lui-même."
              : `Demandé ${montrerMoment(travail.lance_le)} par ${travail.lance_par ?? "l'application"}.`}
            {travail.decide_par &&
              ` ${etat === "abandonne" ? "Abandonné" : "Relancé"} par ${travail.decide_par}.`}
          </span>
        </div>
        <div className="flex flex-wrap gap-2">
          {travail.a_lire && (
            <Button
              variant="outline"
              size="sm"
              aria-label={`Lire le message : ${titre}`}
              aria-disabled={occupe}
              onClick={() => {
                faire(async () => {
                  setMessage(await lire<MessageLu>(`/api/travaux/${travail.id}/message`));
                });
              }}
            >
              Lire le message
            </Button>
          )}
          {(aDecider || recommence) && connu && (
            <Button
              variant="outline"
              size="sm"
              aria-label={`${geste} : ${titre}`}
              aria-disabled={occupe}
              onClick={() => {
                faire(relancer);
              }}
            >
              {geste}
            </Button>
          )}
          {(aDecider || (etat === "attente" && !travail.regulier)) && (
            <Button
              variant="outline"
              size="sm"
              aria-label={`Abandonner : ${titre}`}
              onClick={abandonner}
            >
              Abandonner
            </Button>
          )}
        </div>
      </div>
      {erreur && <Alerte genre="erreur">{erreur}</Alerte>}
      {message && (
        <Message
          message={message}
          fermer={() => {
            setMessage(undefined);
          }}
        />
      )}
    </li>
  );
}

/**
 * Un e-mail qui n'est pas parti, tel que la personne le recevrait. Seul « kora dev » en montre.
 *
 * @param props - Propriétés de la fenêtre.
 * @param props.message - L'e-mail.
 * @param props.fermer - Retire la fenêtre.
 * @returns La fenêtre.
 */
function Message({ message, fermer }: { message: MessageLu; fermer: () => void }) {
  return (
    <Fenetre titre={message.sujet} fermer={fermer}>
      <div className="flex flex-col gap-4 text-sm wrap-anywhere">
        <p className="text-muted-foreground">
          Pour {message.a}. Il n&apos;est pas parti : « kora dev » n&apos;envoie aucun e-mail.
        </p>
        <p className="whitespace-pre-line">{message.texte}</p>
        <div className="flex flex-wrap gap-2">
          {message.bouton && message.page && (
            <a href={message.page} className={buttonVariants()}>
              {message.bouton}
            </a>
          )}
          <Button variant="outline" onClick={fermer}>
            Fermer
          </Button>
        </div>
      </div>
    </Fenetre>
  );
}
