"""Comptes : qui se connecte, et comment.

Un compte appartient à un seul client. La même adresse e-mail chez deux clients
donne deux comptes qui s'ignorent, avec chacun son mot de passe.

- « modeles » décrit les tables ;
- « motdepasse » dit ce qu'est un bon mot de passe et garde son empreinte ;
- « jetons » tire les secrets confiés au navigateur ou mis dans un lien ;
- « sessions » suit les personnes connectées ;
- « double » s'occupe du code du téléphone et des codes de secours ;
- « liens » permet de choisir son mot de passe ;
- « connexion » enchaîne tout cela, et « routes » le donne aux pages ;
- « acces » dit qui peut se servir de chaque route ;
- « limites » ralentit celui qui essaie des mots de passe.

La base ne contient ni mot de passe ni jeton lisible : la voler ne permet pas de
se connecter.
"""
