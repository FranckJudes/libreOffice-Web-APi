FROM ubuntu:22.04

# Installer les dépendances système
RUN apt-get update && apt-get install -y \
    python3 \
    python3-pip \
    xpra \
    libreoffice \
    && rm -rf /var/lib/apt/lists/*

# Créer le répertoire de l'application
WORKDIR /app

# Copier les fichiers de l'application
COPY requirements.txt .
COPY app.py .
COPY templates/ ./templates/

# Installer les dépendances Python
RUN pip3 install -r requirements.txt

# Exposer les ports
EXPOSE 5000  # Flask
EXPOSE 14500 # XPRA

# Commande de démarrage
CMD ["python3", "app.py"]