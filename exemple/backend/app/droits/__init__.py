"""Droits : ce que chaque rôle permet.

- « catalogue » reçoit les droits que chaque module déclare ;
- « modeles » décrit les tables des rôles que chaque client crée ;
- « politique » décide, avec Casbin, si un rôle a un droit.

Ce paquet ne connaît ni les comptes ni les routes. « app.comptes.acces » s'en sert pour
garder les routes, et « app.comptes.roles » pour modifier les rôles.
"""
