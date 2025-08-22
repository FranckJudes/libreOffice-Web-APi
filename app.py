import os
import subprocess
import time
import signal
import logging
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from typing import Optional, List
import uvicorn
import uuid
from pathlib import Path
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
import psutil
import random
import socket

# Configuration du logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Configuration de l'application FastAPI
app = FastAPI(
    title="LibreOffice Web API",
    version="1.0.0",
    description="API pour contrôler LibreOffice via une interface web",
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_url="/openapi.json"
)

# Configuration CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Modèles de données
class DocumentRequest(BaseModel):
    file_path: str
    file_content: Optional[str] = None

class LibreOfficeResponse(BaseModel):
    success: bool
    message: str
    port: Optional[int] = None
    session_id: Optional[str] = None
    document_path: Optional[str] = None

class LibreOfficeStatus(BaseModel):
    running: bool
    message: str
    port: Optional[int] = None
    session_id: Optional[str] = None
    active_documents: List[str] = []

# Dictionnaires pour stocker les états
xpra_processes = {}
active_documents = {}

class LibreOfficeManager:
    def __init__(self):
        self.base_display = 100
        self.base_port = 14500
        self.session_id = str(uuid.uuid4())
        self.documents_dir = "/tmp/documents"
        self.current_display = None
        self.current_port = None
        
        # Créer le répertoire des documents s'il n'existe pas
        os.makedirs(self.documents_dir, exist_ok=True)
    
    def _check_xpra_installed(self):
        """Vérifie si XPRA est installé"""
        try:
            result = subprocess.run(["xpra", "--version"], 
                                  capture_output=True, text=True, timeout=5)
            return result.returncode == 0
        except (subprocess.TimeoutExpired, FileNotFoundError):
            return False
    
    def _get_available_port(self):
        """Trouve un port disponible"""
        port = self.base_port
        max_attempts = 50
        
        for attempt in range(max_attempts):
            test_port = self.base_port + attempt
            try:
                with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                    s.settimeout(1)
                    result = s.connect_ex(('localhost', test_port))
                    if result != 0:  # Port disponible
                        return test_port
            except:
                continue
        return self.base_port + random.randint(1, 1000)
    
    def _get_available_display(self):
        """Trouve un display disponible"""
        display = self.base_display
        max_attempts = 50
        
        for attempt in range(max_attempts):
            test_display = self.base_display + attempt
            # Vérifier si le fichier de verrouillage existe
            lock_file = f"/tmp/.X{test_display}-lock"
            if not os.path.exists(lock_file):
                return f":{test_display}"
        
        return f":{self.base_display + random.randint(1, 100)}"
    
    def _cleanup_display_lock(self, display):
        """Nettoie le fichier de verrouillage du display"""
        try:
            display_num = display.replace(":", "")
            lock_file = f"/tmp/.X{display_num}-lock"
            if os.path.exists(lock_file):
                os.remove(lock_file)
                logger.info(f"Removed lock file: {lock_file}")
        except Exception as e:
            logger.warning(f"Could not remove lock file: {e}")
    
    def _kill_xpra_processes(self, display):
        """Tue proprement les processus XPRA"""
        try:
            # Arrêter XPRA proprement
            stop_cmd = ["xpra", "stop", display]
            subprocess.run(stop_cmd, timeout=10, capture_output=True)
        except (subprocess.TimeoutExpired, FileNotFoundError):
            # Forcer l'arrêt si timeout ou si xpra n'est pas trouvé
            try:
                kill_cmd = ["pkill", "-f", f"xpra.*{display}"]
                subprocess.run(kill_cmd, capture_output=True)
            except:
                pass
        except Exception as e:
            logger.warning(f"Error stopping XPRA: {e}")
        
        # Nettoyer les processus zombies
        try:
            for proc in psutil.process_iter(['pid', 'name', 'cmdline']):
                try:
                    cmdline = proc.info['cmdline'] or []
                    if (any('xpra' in part.lower() for part in cmdline) and 
                        any(display in part for part in cmdline)):
                        proc.terminate()
                        try:
                            proc.wait(timeout=3)
                        except:
                            proc.kill()
                except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.TimeoutExpired):
                    continue
        except Exception as e:
            logger.warning(f"Error cleaning processes: {e}")
        
        # Nettoyer le fichier de verrouillage
        self._cleanup_display_lock(display)
    
    def start_libreoffice_with_xpra(self, document_path: Optional[str] = None):
        """Démarre LibreOffice avec XPRA"""
        try:
            # Vérifier d'abord les prérequis
            if not self._check_xpra_installed():
                raise Exception("XPRA n'est pas installé. Veuillez installer XPRA avec: sudo apt-get install xpra")
            
            # Nettoyer les anciennes sessions
            if self.current_display:
                self._kill_xpra_processes(self.current_display)
                time.sleep(2)
            
            # Obtenir un nouveau display et port
            self.current_display = self._get_available_display()
            self.current_port = self._get_available_port()
            
            # Nettoyer le verrouillage du display avant de commencer
            self._cleanup_display_lock(self.current_display)
            
            # Chemin vers LibreOffice.AppImage
            libreoffice_appimage = "./LibreOffice.AppImage"
            
            # Vérifier que l'AppImage existe
            if not os.path.exists(libreoffice_appimage):
                raise Exception(f"LibreOffice.AppImage non trouvé à l'emplacement: {libreoffice_appimage}")
            
            # Rendre l'AppImage exécutable si nécessaire
            if not os.access(libreoffice_appimage, os.X_OK):
                try:
                    os.chmod(libreoffice_appimage, 0o755)
                    logger.info(f"Made {libreoffice_appimage} executable")
                except Exception as e:
                    logger.warning(f"Could not make AppImage executable: {e}")
            
            # Construire la commande de démarrage simplifiée
            xpra_cmd = [
                "xpra", "start", self.current_display,
                f"--bind-tcp=0.0.0.0:{self.current_port}",
                "--html=on",
                "--start-child=" + libreoffice_appimage,
                "--exit-with-child=yes",
                "--daemon=no",
                "--resize-display=yes",
                "--sharing=yes",
                "--notifications=no",
                "--clipboard=yes",
                "--opengl=no"
            ]
            
            # Ajouter le document si spécifié
            if document_path and os.path.exists(document_path):
                xpra_cmd[-1] = xpra_cmd[-1] + f" '{document_path}'"
            
            logger.info(f"Starting XPRA with command: {' '.join(xpra_cmd)}")
            
            # Exécuter XPRA
            process = subprocess.Popen(
                xpra_cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                preexec_fn=os.setsid
            )
            
            # Attendre un peu pour laisser le processus démarrer
            time.sleep(3)
            
            # Vérifier si le processus est toujours en cours
            if process.poll() is not None:
                stdout, stderr = process.communicate()
                error_msg = f"XPRA process terminated with code {process.returncode}\n"
                error_msg += f"STDOUT: {stdout.decode() if stdout else 'None'}\n"
                error_msg += f"STDERR: {stderr.decode() if stderr else 'None'}"
                raise Exception(error_msg)
            
            # Stocker le processus
            xpra_processes[self.session_id] = {
                'process': process,
                'display': self.current_display,
                'port': self.current_port
            }
            
            if document_path:
                active_documents[self.session_id] = document_path
            
            # Attendre que le service soit opérationnel
            max_retries = 10
            for retry in range(max_retries):
                try:
                    # Vérifier si le port est accessible
                    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                        s.settimeout(1)
                        result = s.connect_ex(('localhost', self.current_port))
                        if result == 0:
                            logger.info(f"XPRA successfully started on port {self.current_port}")
                            return True, f"LibreOffice started on port {self.current_port}", document_path
                    
                    time.sleep(2)
                    logger.info(f"Waiting for XPRA to start... (attempt {retry + 1}/{max_retries})")
                    
                except Exception as e:
                    logger.warning(f"Connection attempt {retry + 1} failed: {e}")
                    time.sleep(2)
            
            # Si le port n'est jamais devenu accessible
            try:
                process.terminate()
                stdout, stderr = process.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                stdout, stderr = process.communicate()
            
            error_msg = "XPRA failed to start properly - port never became accessible\n"
            error_msg += f"STDOUT: {stdout.decode() if stdout else 'None'}\n"
            error_msg += f"STDERR: {stderr.decode() if stderr else 'None'}"
            raise Exception(error_msg)
            
        except Exception as e:
            logger.error(f"Error starting LibreOffice: {str(e)}")
            # Nettoyer en cas d'erreur
            if self.current_display:
                self._kill_xpra_processes(self.current_display)
            return False, str(e), None
    
    def stop_libreoffice(self):
        """Arrête LibreOffice et XPRA"""
        try:
            if self.session_id in xpra_processes:
                display = xpra_processes[self.session_id]['display']
                self._kill_xpra_processes(display)
                
                # Supprimer les références
                if self.session_id in xpra_processes:
                    del xpra_processes[self.session_id]
                if self.session_id in active_documents:
                    del active_documents[self.session_id]
                
                self.current_display = None
                self.current_port = None
                
                logger.info("LibreOffice stopped successfully")
                return True, "LibreOffice stopped successfully"
            else:
                return True, "No active LibreOffice session"
            
        except Exception as e:
            logger.error(f"Error stopping LibreOffice: {str(e)}")
            return False, str(e)
    
    def get_status(self):
        """Vérifie le statut de LibreOffice"""
        try:
            if self.session_id in xpra_processes and self.current_display and self.current_port:
                # Vérifier si le port est accessible
                try:
                    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                        s.settimeout(2)
                        result = s.connect_ex(('localhost', self.current_port))
                        
                        current_documents = []
                        if self.session_id in active_documents:
                            current_documents = [active_documents[self.session_id]]
                        
                        if result == 0:
                            return True, "LibreOffice is running", current_documents
                        else:
                            return False, "LibreOffice is not running", current_documents
                except Exception:
                    return False, "LibreOffice is not running", []
            else:
                return False, "No active session", []
                
        except Exception as e:
            return False, f"Error checking status: {str(e)}", []
    
    def create_document(self, file_name: str, content: Optional[str] = None):
        """Crée un nouveau document"""
        try:
            if not file_name:
                file_name = f"document_{int(time.time())}.odt"
            
            if '.' not in file_name:
                file_name += ".odt"
            
            file_path = os.path.join(self.documents_dir, file_name)
            
            if content:
                with open(file_path, 'w', encoding='utf-8') as f:
                    f.write(content)
            else:
                Path(file_path).touch()
            
            logger.info(f"Document created: {file_path}")
            return True, "Document created successfully", file_path
            
        except Exception as e:
            logger.error(f"Error creating document: {str(e)}")
            return False, str(e), None

# Instance du gestionnaire LibreOffice
lo_manager = LibreOfficeManager()

# Templates
templates = Jinja2Templates(directory="templates")

@app.get("/", response_class=HTMLResponse)
async def root(request: Request):
    return templates.TemplateResponse("index.html", {"request": request})

@app.post("/api/start", response_model=LibreOfficeResponse)
async def start_libreoffice(document_request: Optional[DocumentRequest] = None):
    """Démarrer LibreOffice avec un document optionnel"""
    document_path = None
    
    if document_request and document_request.file_path:
        success, message, doc_path = lo_manager.create_document(
            document_request.file_path, 
            document_request.file_content
        )
        if not success:
            raise HTTPException(status_code=500, detail=message)
        document_path = doc_path
    
    success, message, doc_path = lo_manager.start_libreoffice_with_xpra(document_path)
    
    if not success:
        raise HTTPException(status_code=500, detail=message)
    
    return LibreOfficeResponse(
        success=success,
        message=message,
        port=lo_manager.current_port,
        session_id=lo_manager.session_id,
        document_path=doc_path
    )

@app.post("/api/stop", response_model=LibreOfficeResponse)
async def stop_libreoffice():
    """Arrêter LibreOffice"""
    success, message = lo_manager.stop_libreoffice()
    
    if not success:
        raise HTTPException(status_code=500, detail=message)
    
    return LibreOfficeResponse(
        success=success,
        message=message,
        session_id=lo_manager.session_id
    )

@app.get("/api/status", response_model=LibreOfficeStatus)
async def get_status():
    """Obtenir le statut de LibreOffice"""
    success, message, documents = lo_manager.get_status()
    return LibreOfficeStatus(
        running=success,
        message=message,
        port=lo_manager.current_port if success else None,
        session_id=lo_manager.session_id,
        active_documents=documents
    )

@app.post("/api/restart", response_model=LibreOfficeResponse)
async def restart_libreoffice(document_request: Optional[DocumentRequest] = None):
    """Redémarrer LibreOffice avec un document optionnel"""
    # Arrêter d'abord
    stop_success, stop_message = lo_manager.stop_libreoffice()
    time.sleep(2)
    
    document_path = None
    if document_request and document_request.file_path:
        success, message, doc_path = lo_manager.create_document(
            document_request.file_path, 
            document_request.file_content
        )
        if not success:
            raise HTTPException(status_code=500, detail=message)
        document_path = doc_path
    
    # Puis démarrer
    start_success, start_message, doc_path = lo_manager.start_libreoffice_with_xpra(document_path)
    
    if not start_success:
        raise HTTPException(status_code=500, detail=start_message)
    
    return LibreOfficeResponse(
        success=start_success,
        message=f"Stop: {stop_message}, Start: {start_message}",
        port=lo_manager.current_port,
        session_id=lo_manager.session_id,
        document_path=doc_path
    )

@app.post("/api/documents", response_model=LibreOfficeResponse)
async def create_document(document_request: DocumentRequest):
    """Créer un nouveau document"""
    success, message, file_path = lo_manager.create_document(
        document_request.file_path, 
        document_request.file_content
    )
    
    if not success:
        raise HTTPException(status_code=500, detail=message)
    
    return LibreOfficeResponse(
        success=success,
        message=message,
        document_path=file_path
    )

@app.post("/api/documents/{document_name}/open", response_model=LibreOfficeResponse)
async def open_document(document_name: str):
    """Ouvrir un document spécifique"""
    document_path = os.path.join(lo_manager.documents_dir, document_name)
    
    if not os.path.exists(document_path):
        raise HTTPException(status_code=404, detail="Document not found")
    
    # Arrêter LibreOffice s'il est en cours d'exécution
    stop_success, stop_message = lo_manager.stop_libreoffice()
    time.sleep(2)
    
    # Démarrer LibreOffice avec le document
    success, message, doc_path = lo_manager.start_libreoffice_with_xpra(document_path)
    
    if not success:
        raise HTTPException(status_code=500, detail=message)
    
    return LibreOfficeResponse(
        success=success,
        message=message,
        port=lo_manager.current_port,
        session_id=lo_manager.session_id,
        document_path=doc_path
    )

@app.get("/api/documents", response_model=List[str])
async def list_documents():
    """Lister tous les documents disponibles"""
    try:
        documents = []
        for file in os.listdir(lo_manager.documents_dir):
            if os.path.isfile(os.path.join(lo_manager.documents_dir, file)):
                documents.append(file)
        return documents
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error listing documents: {str(e)}")

if __name__ == '__main__':
    uvicorn.run(app, host="0.0.0.0", port=5000, log_level="info")