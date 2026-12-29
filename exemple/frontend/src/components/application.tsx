"use client";

import { useEffect, useRef, useState } from "react";

import { usePersonne } from "@/components/connecte";
import { Alerte } from "@/components/ui/alerte";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Confirmation } from "@/components/ui/fenetre";
import { useGeste } from "@/components/ui/geste";
import type { MonIdentite } from "@/contrats/installable";
import { envoyer, envoyerFichier, ErreurApi, lire } from "@/lib/api";
import { montrerMoment } from "@/lib/champs";

const ADRESSE = "/api/installable/icone";
const REVENUE = "L'icône de l'application est revenue.";

/**
 * Icône de l'application installée, que l'administrateur d'un client change lui-même.
 *
 * À placer sous `Connecte`, pour qui a le droit « installable.regler ». Le serveur contrôle l'image
 * et dit ce qui ne va pas : la page n'a pas sa propre règle.
 *
 * @returns L'icône et ses deux boutons.
 */
export function Application() {
  const { telephone, secours } = usePersonne();
  const [identite, setIdentite] = useState<MonIdentite>();
  const [panne, setPanne] = useState<string>();
  const [fait, setFait] = useState<string>();
  const [aRetirer, setARetirer] = useState(false);
  const choix = useRef<HTMLInputElement>(null);
  const annonce = useRef<HTMLParagraphElement>(null);
  const { faire, erreur, occupe } = useGeste();
  const { installable } = telephone;

  useEffect(() => {
    if (!installable) return;
    const controle = new AbortController();
    lire<MonIdentite>(ADRESSE, controle.signal).then(setIdentite, (refus: unknown) => {
      if (controle.signal.aborted) return;
      if (!(refus instanceof ErreurApi)) throw refus;
      setPanne(refus.message);
    });
    return () => {
      controle.abort();
    };
    // « secours » : la page revient seule avec la base.
  }, [installable, secours]);

  // Le bouton qui avait ouvert la fenêtre part avec l'icône : le clavier serait perdu.
  useEffect(() => {
    if (fait === REVENUE) annonce.current?.focus();
  }, [fait]);

  /**
   * Envoie l'image choisie.
   *
   * @param image - Le fichier.
   */
  function changer(image: File) {
    setFait(undefined);
    faire(async () => {
      setIdentite(await envoyerFichier<MonIdentite>(ADRESSE, image));
      setFait("L'icône est changée.");
    });
  }

  if (!installable) {
    return (
      <Alerte>Cette application ne s&apos;installe pas : elle n&apos;a pas d&apos;icône.</Alerte>
    );
  }
  if (!identite) {
    return panne ? <Alerte genre="erreur">{panne}</Alerte> : <p role="status">Chargement…</p>;
  }
  const { nom, image, change_le: changeLe } = identite;
  return (
    <Card>
      <CardHeader>
        <CardTitle>Icône sur le téléphone</CardTitle>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        <div className="flex items-center gap-4">
          {/* eslint-disable-next-line @next/next/no-img-element -- l'API la donne déjà à sa taille */}
          <img
            src={image}
            alt={`Icône de ${nom}`}
            width={96}
            height={96}
            className="size-24 shrink-0 rounded-2xl border bg-white"
          />
          <div className="flex min-w-0 flex-col gap-1">
            <p className="font-medium wrap-anywhere">{nom}</p>
            <p className="text-muted-foreground">
              {changeLe
                ? `Votre icône, mise ${montrerMoment(changeLe)}.`
                : "L'icône fournie avec l'application."}
            </p>
          </div>
        </div>
        <p id="regles-de-l-icone">
          Un PNG, un JPEG ou un WebP de 2 Mo au plus. Le mieux : un carré de 512 points de côté,
          avec un peu de vide autour du dessin.
        </p>
        <div className="flex flex-wrap gap-2">
          <input
            ref={choix}
            type="file"
            hidden
            aria-label="Image de l'icône"
            accept="image/png,image/jpeg,image/webp"
            onChange={({ currentTarget }) => {
              const [choisie] = currentTarget.files ?? [];
              // Sinon, choisir de nouveau le même fichier, une fois corrigé, ne ferait rien.
              currentTarget.value = "";
              if (choisie) changer(choisie);
            }}
          />
          <Button
            aria-disabled={occupe}
            aria-describedby="regles-de-l-icone"
            onClick={() => {
              if (!occupe) choix.current?.click();
            }}
          >
            {occupe ? "Envoi…" : "Changer l'icône"}
          </Button>
          {changeLe && (
            <Button
              variant="outline"
              aria-disabled={occupe}
              onClick={() => {
                if (!occupe) setARetirer(true);
              }}
            >
              Revenir à celle de l&apos;application
            </Button>
          )}
        </div>
        {erreur && !fait && <Alerte genre="erreur">{erreur}</Alerte>}
        <p ref={annonce} tabIndex={-1} role="status" className="outline-none empty:hidden">
          {fait}
        </p>
        <p className="text-muted-foreground">
          Un appareil où l&apos;application est déjà installée garde souvent l&apos;ancienne icône.
          Pour voir la nouvelle, retirez l&apos;application de l&apos;appareil, puis installez-la de
          nouveau depuis « Mon compte ».
        </p>
      </CardContent>
      {aRetirer && (
        <Confirmation
          titre="Revenir à l'icône de l'application ?"
          bouton="Revenir"
          confirmer={async () => {
            setIdentite(await envoyer<MonIdentite>("DELETE", ADRESSE));
            setARetirer(false);
            setFait(REVENUE);
          }}
          fermer={() => {
            setARetirer(false);
          }}
        >
          La vôtre sera effacée.
        </Confirmation>
      )}
    </Card>
  );
}
