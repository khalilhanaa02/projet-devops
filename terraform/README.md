# Infrastructure AWS pour K3s

Ce module Terraform prépare deux serveurs Ubuntu dans un même sous-réseau AWS. Le nœud **master** héberge le plan de contrôle K3s et le **worker** accueille les charges de travail. La sortie `ansible_inventory` fournit les adresses à Ansible pour la configuration des serveurs.

> Cette copie contient le code et des paramètres d’exemple. L’état du déploiement du groupe reste sur le poste de gestion. Exécuter une création depuis un clone sans cet état risquerait de dupliquer les ressources et les coûts.

## Architecture

| Élément | Configuration |
| --- | --- |
| Calcul | Deux instances t3.small, crédits CPU Standard, IMDSv2 obligatoire |
| Stockage | Un disque gp3 chiffré de 8 Gio par serveur, supprimé à la résiliation de l’instance |
| Réseau | Un VPC, un sous-réseau dans une seule zone, une table de routage et son association |
| Accès Internet | Passerelle et IPv4 publiques optionnelles via `public_access` |
| SSH | TCP 22 depuis les seules IPv4 autorisées en /32, authentification par clé |
| K3s | TCP 6443 et 10250 entre les membres du groupe de sécurité des nœuds |
| Flannel VXLAN | UDP 8472 entre les nœuds lorsque `vxlan` est activé |

Le réseau d’exemple utilise `10.42.0.0/16`. Cette plage est aussi celle des Pods par défaut dans K3s. Pour éviter le conflit, le groupe a retenu `10.244.0.0/16` pour les Pods, `10.96.0.0/16` pour les Services et `10.96.0.10` pour le DNS du cluster. Ces paramètres se règlent dans K3s.

## Vérifier le code

Depuis le dossier contenant ce README, avec Terraform 1.9 à 1.x installé, lancer les commandes suivantes. La première télécharge le fournisseur HashiCorp AWS. Les tests utilisent un fournisseur simulé et ne nécessitent aucun identifiant AWS.

~~~shell
terraform init -backend=false
terraform fmt -check
terraform validate
terraform test
~~~

Les huit scénarios de `lab.tftest.hcl` contrôlent le tunnel optionnel, les clés SSH, le dimensionnement, le réseau privé, la restriction SSH à une IPv4, le rejet d’une ouverture SSH mondiale et le réseau public avec VXLAN.

## Paramétrage local

1. Pour un nouvel environnement, copier `terraform.tfvars.example` vers `terraform.tfvars`. Renseigner le compte, le profil AWS local, une AMI Ubuntu x86_64 de la région choisie et le nom de la paire de clés.
2. Pour enregistrer une nouvelle clé, préciser le chemin du fichier public OpenSSH dans `ssh_public_key_path`. Sinon, utiliser une paire EC2 existante dans cette région.
3. Le modèle démarre en mode privé. Prévoir une liaison au VPC et une solution de téléchargement des paquets. Pour un accès public, activer `public_access` et limiter `ssh_sources` aux IPv4 de confiance en /32. Vérifier les coûts et le plan avant tout déploiement.
4. Le tunnel EC2 Instance Connect est optionnel et désactivé dans le modèle. Son activation nécessite un rôle de service AWS et des droits IAM spécifiques. La création du point d’accès du groupe reste en attente de cette autorisation.

## Passage à Ansible

Depuis le dossier qui détient le bon état Terraform, lorsque les instances sont démarrées et leurs adresses à jour, afficher l’inventaire avec `terraform output -raw ansible_inventory`. Les groupes sont `master` et `worker`, l’utilisateur SSH est `ubuntu`. Après un arrêt suivi d’un démarrage, les IPv4 publiques peuvent changer.

Ne jamais publier l’état, un plan enregistré, les clés, le fichier de variables local ou l’inventaire réel. Le fichier `.terraform.lock.hcl` conserve la version du fournisseur et ses empreintes pour l’équipe.
