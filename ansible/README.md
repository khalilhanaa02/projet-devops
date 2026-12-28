# Football-App — Automatisation avec Ansible

**Responsable Ansible : Nouhaila Khabar**

## 1. Présentation

Cette partie du projet DevOps a pour objectif d'automatiser la configuration
de l'infrastructure AWS, l'installation du cluster Kubernetes et le
déploiement de l'application Football-App à l'aide d'Ansible.

L'automatisation permet de garantir la reproductibilité, la cohérence
et l'idempotence de la configuration des serveurs.

Les principales fonctionnalités sont :

- Configuration automatique des serveurs Ubuntu.
- Connexion SSH sécurisée via AWS Systems Manager (SSM).
- Installation et configuration de Docker.
- Installation de Kubernetes avec K3s.
- Configuration automatique du Master et du Worker.
- Récupération automatique du token K3s.
- Vérification de la communication inter-Pods.
- Déploiement automatique de Football-App.
- Gestion des permissions Kubernetes avec RBAC.
- Vérification automatique de la disponibilité HTTP.
- Prise en charge des tags Docker dynamiques pour le CI/CD.

---

## 2. Architecture de l'infrastructure

L'infrastructure repose sur deux instances AWS EC2 préalablement
créées par le responsable de l'infrastructure Cloud.

| Machine | Rôle | Système | CPU | RAM |
|---------|------|---------|-----|-----|
| master-01 | K3s Server | Ubuntu 24.04 LTS | 2 vCPU | 2 Gio |
| worker-01 | K3s Agent | Ubuntu 24.04 LTS | 2 vCPU | 2 Gio |

### Architecture générale

```mermaid
flowchart TD
    A[Machine de contrôle Ansible]
    B[AWS Systems Manager]
    C[EC2 Master - K3s Server]
    D[EC2 Worker - K3s Agent]
    E[Kubernetes Cluster]
    F[Football-App Deployment]
    G[Football-App Service]
    H[GitHub Container Registry]

    A --> B
    B --> C
    B --> D
    C --> E
    D --> E
    E --> F
    H --> F
    G --> F
```

### Configuration réseau

| Paramètre | Valeur |
|-----------|--------|
| Région AWS | eu-north-1 |
| Accès distant | SSH via AWS SSM |
| Réseau des Pods | 10.244.0.0/16 |
| Réseau des Services | 10.96.0.0/16 |
| Distribution Kubernetes | K3s |
| Container Runtime Kubernetes | containerd |
| Namespace applicatif | football-app |

Docker est installé sur les deux instances.
K3s utilise son propre moteur containerd pour exécuter les conteneurs
Kubernetes.

---

## 3. Technologies utilisées

| Technologie | Utilisation |
|-------------|-------------|
| Ansible | Automatisation de la configuration |
| AWS EC2 | Hébergement des serveurs |
| AWS Systems Manager | Connexion distante sécurisée |
| AWS CLI | Interaction avec les services AWS |
| Ubuntu Server | Système d'exploitation |
| Docker | Gestion des conteneurs |
| K3s | Distribution Kubernetes légère |
| Kubernetes | Orchestration des conteneurs |
| Jinja2 | Génération dynamique des manifests |
| RBAC | Gestion des autorisations Kubernetes |
| GitHub | Gestion du code source |
| GHCR | Stockage des images Docker |

---

## 4. Structure du projet

```text
ansible/
├── ansible.cfg
├── .gitignore
├── README.md
├── site.yml
├── group_vars/
│   └── all.yml
├── inventory/
│   ├── group_vars/
│   │   └── kubernetes.yml
│   ├── hosts.ini.example
│   └── local.ini
├── manifests/
│   └── tests/
│       ├── busybox-worker.yml
│       └── nginx-master.yml
├── playbooks/
│   ├── setup.yml
│   ├── install-docker.yml
│   ├── install-kubernetes.yml
│   ├── deploy-app.yml
│   ├── configure-rbac.yml
│   ├── test-local.yml
│   └── test-network.yml
└── roles/
    ├── common/
    ├── docker/
    ├── master/
    ├── worker/
    ├── deploy/
    └── rbac/
```

### Description des principaux fichiers

| Fichier ou dossier | Description |
|--------------------|-------------|
| ansible.cfg | Configuration générale d'Ansible |
| site.yml | Playbook principal |
| inventory/ | Inventaire des machines |
| group_vars/ | Variables communes |
| playbooks/ | Scénarios d'automatisation |
| roles/ | Rôles Ansible réutilisables |
| manifests/ | Ressources Kubernetes de test |
| .gitignore | Exclusion des fichiers sensibles |

---

## 5. Prérequis

### Machine de contrôle

L'environnement utilisé pour les tests est composé de :

- Ubuntu 24.04 LTS.
- Python 3.12.
- Ansible Core 2.16.3.
- AWS CLI v2.
- AWS Session Manager Plugin.
- OpenSSH.
- Git.

### Instances AWS

- Deux instances EC2 Ubuntu démarrées.
- Python 3 installé.
- Utilisateur ubuntu avec accès sudo.
- Clé publique SSH configurée.
- Agent AWS SSM opérationnel.
- Permissions IAM nécessaires.
- Communication réseau autorisée entre les deux instances.

### Vérification des outils

```bash
ansible --version
python3 --version
aws --version
session-manager-plugin --version
git --version
```

---

## 6. Configuration de l'accès AWS SSM

AWS Systems Manager permet d'établir les connexions SSH sans dépendre
d'une adresse IP publique fixe sur la machine de contrôle.

### Vérification de l'identité AWS

```bash
aws sts get-caller-identity --profile mon-profil
```

### Vérification des instances SSM

```bash
aws ssm describe-instance-information \
  --profile mon-profil \
  --region eu-north-1 \
  --query 'InstanceInformationList[].[InstanceId,PingStatus]' \
  --output table
```

Les deux instances doivent avoir le statut `Online`.

### Configuration SSH

Modifier le fichier suivant :

```bash
nano ~/.ssh/config
```

Exemple de configuration :

```sshconfig
Host aws-master
    HostName i-ID_DU_MASTER

Host aws-worker
    HostName i-ID_DU_WORKER

Host aws-master aws-worker
    User ubuntu
    IdentityFile ~/.ssh/ansible_aws
    IdentitiesOnly yes
    ProxyCommand aws ssm start-session --profile mon-profil --region eu-north-1 --target %h --document-name AWS-StartSSHSession --parameters portNumber=%p
```

Remplacer les identifiants des instances, le profil AWS et le chemin
de la clé privée par les valeurs appropriées.

Vérifier les empreintes SSH auprès du responsable AWS lors de la
première connexion.

### Test des connexions SSH

```bash
ssh aws-master hostname
ssh aws-worker hostname
```

---

## 7. Configuration de l'inventaire Ansible

Depuis le dossier Ansible du projet :

```bash
cd ~/projet-devops/ansible
```

Créer l'inventaire local à partir du fichier exemple :

```bash
cp -n inventory/hosts.ini.example inventory/hosts.ini
```

Adapter le fichier `inventory/hosts.ini` :

```ini
[master]
master-01 ansible_host=aws-master node_private_ip=IP_PRIVEE_MASTER

[worker]
worker-01 ansible_host=aws-worker node_private_ip=IP_PRIVEE_WORKER

[kubernetes:children]
master
worker

[kubernetes:vars]
ansible_connection=ssh
ansible_user=ubuntu
ansible_port=22
ansible_python_interpreter=/usr/bin/python3
```

Remplacer les adresses privées par celles des instances EC2.

Vérifier également les paramètres réseau dans :

```text
inventory/group_vars/kubernetes.yml
```

Les réseaux Kubernetes ne doivent pas entrer en conflit avec
le réseau AWS existant.

### Vérification de l'inventaire

```bash
ansible-inventory --graph
```

### Test de communication Ansible

```bash
ansible kubernetes -m ping
```

Résultat attendu :

```text
master-01 | SUCCESS => {
    "changed": false,
    "ping": "pong"
}

worker-01 | SUCCESS => {
    "changed": false,
    "ping": "pong"
}
```

---

## 8. Description des rôles Ansible

### 8.1. Rôle common

Ce rôle assure la préparation initiale des machines.

Il permet de centraliser la configuration commune aux deux serveurs
et de préparer les prérequis nécessaires aux autres rôles.

```bash
ansible-playbook playbooks/setup.yml
```

### 8.2. Rôle docker

Ce rôle automatise l'installation et la configuration de Docker
sur les deux instances AWS.

```bash
ansible-playbook playbooks/install-docker.yml
```

Vérification :

```bash
ansible kubernetes -m command -a "docker --version"
```

### 8.3. Rôle master

Ce rôle automatise la configuration du serveur Kubernetes K3s.

Principales opérations :

- Vérification des prérequis système.
- Vérification de la configuration réseau.
- Génération de la configuration K3s avec Jinja2.
- Installation de K3s Server.
- Activation et démarrage du service K3s.
- Vérification de la disponibilité de l'API Kubernetes.
- Vérification du statut Ready du Master.
- Récupération automatique du token K3s.

### 8.4. Rôle worker

Ce rôle automatise l'intégration du Worker au cluster Kubernetes.

Principales opérations :

- Vérification des prérequis.
- Utilisation du token récupéré depuis le Master.
- Génération de la configuration K3s Agent.
- Installation de K3s Agent.
- Démarrage du service.
- Intégration du Worker au cluster.
- Vérification du statut Ready.

Exécution des rôles Master et Worker :

```bash
ansible-playbook playbooks/install-kubernetes.yml
```

### 8.5. Rôle deploy

Ce rôle automatise le déploiement de Football-App sur Kubernetes.

Les ressources Kubernetes sont générées dynamiquement à partir
de templates Jinja2.

| Template | Ressource Kubernetes |
|----------|----------------------|
| namespace.yaml.j2 | Namespace |
| deployment.yaml.j2 | Deployment |
| service.yaml.j2 | Service |

Le rôle assure également :

- Le déploiement des Pods.
- La mise à jour progressive de l'application.
- La vérification du rollout Kubernetes.
- La récupération des informations des Pods.
- La récupération de l'adresse IP du Service.
- Le test HTTP automatique.

```bash
ansible-playbook playbooks/deploy-app.yml
```

### 8.6. Rôle rbac

Ce rôle automatise la gestion des autorisations Kubernetes
dans le namespace de l'application.

Il utilise les ressources suivantes :

- Role.
- RoleBinding.

```bash
ansible-playbook playbooks/configure-rbac.yml
```

---

## 9. Exécution globale du projet

Le fichier `site.yml` centralise l'ensemble des playbooks principaux.

| Ordre | Rôle | Tag |
|-------|------|-----|
| 1 | common | common |
| 2 | docker | docker |
| 3 | master | kubernetes |
| 4 | worker | kubernetes |
| 5 | deploy | deploy |
| 6 | rbac | rbac |

### Vérification de la syntaxe

```bash
ansible-playbook site.yml --syntax-check
```

### Affichage des tags

```bash
ansible-playbook site.yml --list-tags
```

### Simulation

```bash
ansible-playbook site.yml --check
```

Certaines tâches nécessitent une exécution réelle et sont ignorées
pendant la simulation.

### Exécution complète

```bash
ansible-playbook site.yml
```

Avant une exécution sur un cluster existant, vérifier que le tag
Docker configuré correspond à la version souhaitée de l'application.

### Exécution sélective avec les tags

```bash
ansible-playbook site.yml --tags common
```

```bash
ansible-playbook site.yml --tags docker
```

```bash
ansible-playbook site.yml --tags kubernetes
```

```bash
ansible-playbook site.yml --tags deploy
```

```bash
ansible-playbook site.yml --tags rbac
```

Les rôles doivent disposer de leurs prérequis avant une exécution
sélective.

---

## 10. Vérification du cluster Kubernetes

### Vérification des nœuds

```bash
ansible master -m command \
  -a "k3s kubectl get nodes -o wide" --become
```

Résultat attendu :

| NAME | STATUS | ROLES |
|------|--------|-------|
| master-01 | Ready | control-plane |
| worker-01 | Ready | none |

### Vérification des Pods système

```bash
ansible master -m command \
  -a "k3s kubectl get pods -A" --become
```

### Test de communication inter-Pods

Un playbook spécifique permet de vérifier la communication réseau
entre les deux nœuds Kubernetes.

```bash
ansible-playbook playbooks/test-network.yml
```

Scénario du test :

- Création d'un namespace temporaire.
- Déploiement d'un Pod Nginx sur le Master.
- Déploiement d'un Pod BusyBox sur le Worker.
- Envoi d'une requête HTTP depuis BusyBox vers Nginx.
- Vérification de la réponse HTTP.
- Suppression des ressources temporaires après réussite.

La communication HTTP inter-Pods a été validée.

Vérifier également la suppression du namespace temporaire
`ansible-network-test` après l'exécution.

---

## 11. Déploiement de Football-App

### Configuration de l'application

| Paramètre | Valeur |
|-----------|--------|
| Application | Football-App |
| Image Docker | ghcr.io/younessaounam/football-app:phase3 |
| Namespace | football-app |
| Deployment | football-app |
| Replicas | 2 |
| Service | football-app-service |
| Type de Service | ClusterIP |
| Port du Service | 80 |
| Port du conteneur | 8000 |
| Health Endpoint | /health |
| Stratégie | RollingUpdate |

### Mécanismes de disponibilité

Le Deployment Kubernetes utilise :

- Deux réplicas de l'application.
- Une stratégie RollingUpdate.
- Une Readiness Probe.
- Une Liveness Probe.
- Des limites de consommation CPU et mémoire.
- Un contrôle HTTP automatique.

### Vérification du Deployment

```bash
ansible master -m command \
  -a "k3s kubectl get deployment -n football-app" --become
```

### Vérification des Pods

```bash
ansible master -m command \
  -a "k3s kubectl get pods -n football-app -o wide" --become
```

### Vérification du Service

```bash
ansible master -m command \
  -a "k3s kubectl get svc -n football-app" --become
```

Résultats attendus :

- Deployment disponible à 2/2.
- Deux Pods Running et Ready.
- Service ClusterIP opérationnel.
- Retour HTTP 200 sur /health.

---

## 12. Accès à l'application via SSH et SSM

Le Service Kubernetes est de type ClusterIP.

Un tunnel SSH via AWS Systems Manager permet d'accéder à
l'application depuis la machine de contrôle.

### Récupération de l'adresse IP du Service

```bash
SERVICE_IP=$(ssh aws-master "sudo k3s kubectl get svc football-app-service -n football-app -o jsonpath='{.spec.clusterIP}'")
```

```bash
echo "$SERVICE_IP"
```

### Création du tunnel SSH

```bash
ssh -N -o ExitOnForwardFailure=yes \
  -L "127.0.0.1:8080:${SERVICE_IP}:80" aws-master
```

Garder ce terminal ouvert pendant l'utilisation de l'application.

### Accès depuis le navigateur

http://localhost:8080

### Test HTTP dans un deuxième terminal

```bash
curl http://localhost:8080/health
```

Réponse obtenue :

```json
{
  "service": "football-hub",
  "status": "ok"
}
```

---

## 13. Gestion des accès Kubernetes avec RBAC

Le mécanisme RBAC permet d'attribuer des permissions spécifiques
aux utilisateurs Kubernetes.

### Configuration du compte de validation

| Paramètre | Valeur |
|-----------|--------|
| Utilisateur | football-reviewer |
| Namespace | football-app |
| Role | football-reviewer-role |
| RoleBinding | football-reviewer-binding |

Les permissions permettent notamment :

- La consultation des Pods.
- La consultation des Deployments.
- La consultation des Services.
- La consultation des logs.
- Le port-forward dans le namespace football-app.

Les certificats personnels et les fichiers kubeconfig sont
distribués séparément.

### Vérification des permissions autorisées

```bash
ansible master -m command \
  -a "k3s kubectl auth can-i create pods --subresource=portforward -n football-app --as=football-reviewer" --become
```

Résultat attendu :

```text
yes
```

### Vérification des restrictions

```bash
ansible master -m command \
  -a "k3s kubectl auth can-i create pods --subresource=portforward -n kube-system --as=football-reviewer" --become
```

Résultat attendu :

```text
no
```

Le code de retour 1 associé au refus est attendu pour ce test.

### Accès pour le responsable Kubernetes

Avec son kubeconfig personnel et son tunnel SSM actif :

```bash
kubectl port-forward service/football-app-service 8080:80 -n football-app
```

---

## 14. Intégration avec le pipeline CI/CD

Le rôle deploy prend en charge les versions dynamiques
des images Docker grâce aux variables Ansible.

Extrait du template Jinja2 :

```yaml
image: "{{ app_image }}:{{ app_tag }}"
```

Le pipeline CI/CD peut transmettre le tag de l'image nouvellement
publiée sur GitHub Container Registry.

### Commande de déploiement pour le pipeline

Depuis la racine du dépôt :

```bash
cd ansible

: "${IMAGE_TAG:?Définir IMAGE_TAG avec le tag publié sur GHCR}"

ansible-playbook playbooks/deploy-app.yml \
  -e "app_tag=${IMAGE_TAG}"
```

### Processus cible

1. Modification du code source.
2. Push sur GitHub.
3. Exécution des tests automatiques.
4. Construction de l'image Docker.
5. Publication de l'image sur GHCR.
6. Déclenchement du playbook Ansible.
7. Mise à jour du Deployment Kubernetes.
8. Vérification du rollout.
9. Vérification automatique du statut HTTP 200.

Le runner CI/CD doit disposer de ses propres accès AWS,
de la configuration SSH, de l'inventaire Ansible et des outils
nécessaires à la connexion SSM.

L'intégration complète du pipeline reste à valider avec
le responsable CI/CD.

---

## 15. Vérification de l'idempotence

L'idempotence garantit qu'une nouvelle exécution du playbook
sur une infrastructure déjà configurée ne provoque aucune
modification inutile.

Commande utilisée :

```bash
ansible-playbook site.yml
```

### Résultats obtenus lors de la validation globale

| Machine | OK | Changed | Unreachable | Failed | Skipped |
|---------|----|---------|-------------|--------|---------|
| master-01 | 59 | 0 | 0 | 0 | 3 |
| worker-01 | 38 | 0 | 0 | 0 | 3 |

### Interprétation

- 97 tâches comptabilisées comme réussies sur les deux machines.
- Aucune modification supplémentaire.
- Aucun serveur inaccessible.
- Aucune tâche en échec.

L'idempotence globale a été validée lors de cette exécution.

Les compteurs peuvent varier selon l'état de l'infrastructure
et les évolutions du projet.

---

## 16. Sécurité

Les mesures suivantes sont appliquées dans le cadre du projet :

- Connexion distante via AWS Systems Manager.
- Authentification SSH par clé.
- Gestion des autorisations Kubernetes avec RBAC.
- Utilisation de certificats Kubernetes personnels.
- Limitation des permissions au namespace applicatif.
- Désactivation du montage automatique du token ServiceAccount
  dans les Pods de l'application.
- Utilisation de références Kubernetes Secret pour les données sensibles.
- Exclusion des fichiers sensibles du dépôt Git.

Les éléments suivants ne doivent jamais être publiés sur GitHub :

- Clés privées SSH.
- Identifiants AWS.
- Tokens K3s.
- Fichiers kubeconfig personnels.
- Clés API.
- Mots de passe.
- Inventaire réel contenant les informations d'accès.

Le fichier `.gitignore` contribue à empêcher leur publication
accidentelle.

---

## 17. Dépannage

| Problème | Vérification recommandée |
|----------|--------------------------|
| UNREACHABLE | Vérifier Internet, SSH et AWS SSM |
| Connection timed out | Vérifier le délai SSH et la disponibilité SSM |
| Unable to locate credentials | Vérifier le profil AWS |
| ImagePullBackOff | Vérifier le nom et le tag de l'image Docker |
| CrashLoopBackOff | Consulter les logs des Pods |
| Pending | Vérifier les ressources disponibles sur les nœuds |
| Forbidden | Vérifier les permissions RBAC |
| HTTP Health Check Failed | Vérifier le Service, les Pods et /health |
| Rollout timeout | Examiner les événements Kubernetes |

### Commandes de diagnostic

```bash
ansible kubernetes -m ping
```

```bash
ansible master -m command \
  -a "k3s kubectl get nodes" --become
```

```bash
ansible master -m command \
  -a "k3s kubectl get pods -A" --become
```

```bash
ansible master -m command \
  -a "k3s kubectl get events -n football-app" --become
```

---

## 18. Références

- [Ansible Documentation](https://docs.ansible.com/)
- [AWS Systems Manager](https://docs.aws.amazon.com/systems-manager/)
- [K3s Documentation](https://docs.k3s.io/)
- [Kubernetes Documentation](https://kubernetes.io/docs/)
- [Docker Documentation](https://docs.docker.com/)

---

## 19. Auteur

**Nouhaila Khabar**

Responsable de l'automatisation Ansible.

Projet DevOps — Football-App

Branche de développement : `feature/ansible-nouhaila`

Dépôt GitHub :
https://github.com/khalilhanaa02/projet-devops
