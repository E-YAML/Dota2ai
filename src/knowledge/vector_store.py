from pathlib import Path
from typing import Optional, List, Dict, Any
import uuid
import json

import chromadb

from src.config import settings
from src.knowledge.models import PatchNote

class VectorStore:
    def __init__(self, persist_dir: Optional[Path] = None):
        self.persist_dir = persist_dir or settings.chroma_dir
        self.client = chromadb.PersistentClient(path=str(self.persist_dir))
        
        self.mechanics = self.client.get_or_create_collection("mechanics")
        self.patch_history = self.client.get_or_create_collection("patch_history")
        self.guides = self.client.get_or_create_collection("guides")

    def _get_collection_by_name(self, name: str):
        if name == "mechanics":
            return self.mechanics
        elif name == "patch_history":
            return self.patch_history
        elif name == "guides":
            return self.guides
        else:
            return self.client.get_or_create_collection(name)

    def add_documents(
        self, 
        collection_name: str, 
        documents: list[str], 
        metadatas: Optional[list[dict]] = None, 
        ids: Optional[list[str]] = None,
        batch_size: int = 1000
    ):
        collection = self._get_collection_by_name(collection_name)
        
        if ids is None:
            ids = [str(uuid.uuid4()) for _ in documents]
            
        for i in range(0, len(documents), batch_size):
            b_docs = documents[i:i + batch_size]
            b_ids = ids[i:i + batch_size]
            b_meta = metadatas[i:i + batch_size] if metadatas is not None else None
            
            collection.add(
                documents=b_docs,
                metadatas=b_meta,
                ids=b_ids
            )

    def search(self, collection_name: str, query: str, n_results: int = 5) -> list[dict]:
        collection = self._get_collection_by_name(collection_name)
        
        results = collection.query(
            query_texts=[query],
            n_results=n_results
        )
        
        formatted_results = []
        if results.get('documents') and len(results['documents']) > 0:
            docs = results['documents'][0]
            metas = results['metadatas'][0] if results.get('metadatas') else [{}] * len(docs)
            distances = results['distances'][0] if results.get('distances') else [0.0] * len(docs)
            
            for doc, meta, dist in zip(docs, metas, distances):
                formatted_results.append({
                    "document": doc,
                    "metadata": meta,
                    "distance": dist
                })
                
        return formatted_results

    def clear_collection(self, collection_name: str):
        self.client.delete_collection(collection_name)
        if collection_name == "mechanics":
            self.mechanics = self.client.create_collection("mechanics")
        elif collection_name == "patch_history":
            self.patch_history = self.client.create_collection("patch_history")
        elif collection_name == "guides":
            self.guides = self.client.create_collection("guides")

    def index_patch_notes(self, patch_notes: list[PatchNote]):
        documents = []
        metadatas = []
        ids = []
        
        for i, patch in enumerate(patch_notes):
            version = patch.patch_version
            target = patch.target or "general"
            changes_text = "; ".join(patch.changes) if patch.changes else ""
            doc_str = f"Patch {version} - {patch.category} - {target}: {changes_text}"
            documents.append(doc_str)
            metadatas.append({"version": version, "category": patch.category, "target": target})
            ids.append(f"patch_{version}_{patch.category}_{target}_{i}")
            
        if documents:
            self.add_documents("patch_history", documents, metadatas, ids)

    def index_mechanics(self, documents: list[dict]):
        docs = []
        metadatas = []

        for item in documents:
            content = item.get("content", "")
            meta = dict(item.get("metadata", {}))
            if item.get("category") and "category" not in meta:
                meta["category"] = item["category"]
            if item.get("title") and "title" not in meta:
                meta["title"] = item["title"]
            if not meta:
                meta["source"] = "mechanics"
            docs.append(content)
            metadatas.append(meta)

        if docs:
            self.add_documents("mechanics", docs, metadatas)

    def get_collection_count(self, collection_name: str) -> int:
        collection = self._get_collection_by_name(collection_name)
        return collection.count()
