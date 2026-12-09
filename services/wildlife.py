"""Step 8: Wildlife Detection, Universal Species Classification & Population Intelligence.

Provides:
- Real species classification on cropped animal detections (via torchvision ResNet50 when available)
- Universal species profile lookup:
  1. Built-in curated profiles (extant + extinct/rare wildlife)
  2. Live Wikipedia + GBIF Species API enrichment with in-memory caching for ANY world species
  3. Clean offline fallback
- Wildlife occurrence & population statistics
"""

from collections import Counter, defaultdict
from datetime import datetime
from functools import lru_cache
import json
import re
import threading
import urllib.parse
import urllib.request

import cv2

DEFAULT_SPECIES_BY_CLASS = {
    "animal": "Wildlife (Unclassified)",
    "person": "Human",
    "vehicle": "Vehicle",
}

SPECIES_PROFILES = {
    "Bengal Tiger": {
        "scientific_name": "Panthera tigris tigris",
        "conservation_status": "Endangered (IUCN)",
        "global_population": "~3,167–3,682 in India (NTCA)",
        "habitat": "Tropical moist & dry deciduous forests, grasslands, mangroves",
        "diet": "Carnivore (deer, wild boar, gaur)",
        "activity_pattern": "Crepuscular / Nocturnal",
        "notes": "Apex predator; territorial and solitary. Key indicator of forest ecosystem health.",
    },
    "Indian Leopard": {
        "scientific_name": "Panthera pardus fusca",
        "conservation_status": "Vulnerable (IUCN)",
        "global_population": "~13,874 in India",
        "habitat": "Forests, scrubland, rocky hills, forest-edge agricultural zones",
        "diet": "Carnivore (chital, langur, wild boar, small mammals)",
        "activity_pattern": "Nocturnal / Crepuscular",
        "notes": "Highly adaptable climber; often drags prey into trees to avoid larger predators.",
    },
    "Asian Elephant": {
        "scientific_name": "Elephas maximus",
        "conservation_status": "Endangered (IUCN)",
        "global_population": "~40,000–50,000 globally",
        "habitat": "Tropical & subtropical broadleaf forests, grasslands",
        "diet": "Herbivore (grasses, bark, bamboo, fruits)",
        "activity_pattern": "Diurnal / Crepuscular",
        "notes": "Keystone megaherbivore that shapes forest structure and disperses seeds over long distances.",
    },
    "African Elephant": {
        "scientific_name": "Loxodonta africana",
        "conservation_status": "Endangered (IUCN)",
        "global_population": "~415,000 across Africa",
        "habitat": "Savannas, forests, deserts, marshes",
        "diet": "Herbivore (grasses, leaves, bark, fruit)",
        "activity_pattern": "Diurnal / Crepuscular",
        "notes": "Largest living land animal; vital ecosystem engineer.",
    },
    "Spotted Deer": {
        "scientific_name": "Axis axis",
        "conservation_status": "Least Concern (IUCN)",
        "global_population": "Common across Indian forest reserves",
        "habitat": "Open woodlands, forest clearings, riverine grasslands",
        "diet": "Herbivore (grasses, shoots, fallen fruits)",
        "activity_pattern": "Diurnal / Crepuscular",
        "notes": "Social herd animal; primary prey base for tigers, leopards, and dholes.",
    },
    "Wild Boar": {
        "scientific_name": "Sus scrofa",
        "conservation_status": "Least Concern (IUCN)",
        "global_population": "Widespread and abundant",
        "habitat": "Forests, shrublands, wetlands, agricultural edges",
        "diet": "Omnivore (roots, tubers, insects, carrion)",
        "activity_pattern": "Nocturnal / Crepuscular",
        "notes": "Important soil aerator through rooting behavior; travels in sounders.",
    },
    "Sloth Bear": {
        "scientific_name": "Melursus ursinus",
        "conservation_status": "Vulnerable (IUCN)",
        "global_population": "~10,000–20,000 globally",
        "habitat": "Dry & moist deciduous forests, rocky outcrops",
        "diet": "Omnivore / Myrmecophage (termites, ants, honey, fruits)",
        "activity_pattern": "Nocturnal",
        "notes": "Uses long curved claws to excavate termite mounds; mothers carry cubs on their backs.",
    },
    "Indian Peafowl": {
        "scientific_name": "Pavo cristatus",
        "conservation_status": "Least Concern (IUCN)",
        "global_population": "Abundant across South Asia",
        "habitat": "Open forest, scrub, cultivated edges near water",
        "diet": "Omnivore (seeds, insects, small reptiles)",
        "activity_pattern": "Diurnal",
        "notes": "National bird of India; loud alarm calls often alert other wildlife to predators.",
    },
    "Red Fox": {
        "scientific_name": "Vulpes vulpes",
        "conservation_status": "Least Concern (IUCN)",
        "global_population": "Widespread across Northern Hemisphere",
        "habitat": "Forests, grasslands, mountains, scrub",
        "diet": "Omnivore (rodents, birds, insects, berries)",
        "activity_pattern": "Nocturnal / Crepuscular",
        "notes": "Agile solitary hunter with acute hearing.",
    },
    "Bonnet Macaque": {
        "scientific_name": "Macaca radiata",
        "conservation_status": "Vulnerable (IUCN)",
        "global_population": "Declining due to habitat fragmentation",
        "habitat": "Tropical forests, riverbanks, woodland edges in southern India",
        "diet": "Omnivore (fruits, leaves, insects, seeds)",
        "activity_pattern": "Diurnal",
        "notes": "Lives in multi-male, multi-female troops; important seed disperser.",
    },
    "Sambar Deer": {
        "scientific_name": "Rusa unicolor",
        "conservation_status": "Vulnerable (IUCN)",
        "global_population": "Declining regionally due to poaching",
        "habitat": "Dense hill forests and wooded valleys near water",
        "diet": "Herbivore (browse, grasses, aquatic plants)",
        "activity_pattern": "Nocturnal / Crepuscular",
        "notes": "Largest deer species native to the Indian subcontinent.",
    },
    "Zebra": {
        "scientific_name": "Equus quagga",
        "conservation_status": "Near Threatened (IUCN)",
        "global_population": "~500,000 Plains Zebras globally",
        "habitat": "Savannas, open grasslands, woodlands across eastern and southern Africa",
        "diet": "Herbivore (tall and short grasses, occasional shrubs)",
        "activity_pattern": "Diurnal",
        "notes": "Social herd animal; distinctive black-and-white stripes aid thermoregulation and confuse predators.",
    },
    "Lion": {
        "scientific_name": "Panthera leo",
        "conservation_status": "Vulnerable (IUCN)",
        "global_population": "~23,000–25,000 in the wild",
        "habitat": "Savannas, grasslands, open woodlands",
        "diet": "Carnivore (zebras, wildebeest, buffalo, antelope)",
        "activity_pattern": "Nocturnal / Crepuscular",
        "notes": "Only social felid living in prides; apex predator of savanna ecosystems.",
    },
    "Cheetah": {
        "scientific_name": "Acinonyx jubatus",
        "conservation_status": "Vulnerable (IUCN)",
        "global_population": "~6,500–7,100 mature individuals",
        "habitat": "Open grasslands, savannas, arid scrublands",
        "diet": "Carnivore (gazelles, impalas, hares)",
        "activity_pattern": "Diurnal",
        "notes": "Fastest land mammal (up to 110 km/h in short bursts).",
    },
    "Giraffe": {
        "scientific_name": "Giraffa camelopardalis",
        "conservation_status": "Vulnerable (IUCN)",
        "global_population": "~117,000 across Africa",
        "habitat": "Savannas, open woodlands",
        "diet": "Herbivore (acacia leaves, shoots, fruits)",
        "activity_pattern": "Diurnal",
        "notes": "Tallest living terrestrial animal; plays a key role in canopy browsing.",
    },
    "Hippopotamus": {
        "scientific_name": "Hippopotamus amphibius",
        "conservation_status": "Vulnerable (IUCN)",
        "global_population": "~115,000–130,000",
        "habitat": "Rivers, lakes, wetlands adjacent to grasslands",
        "diet": "Herbivore (short grasses grazed at night)",
        "activity_pattern": "Nocturnal (grazing) / Diurnal (aquatic)",
        "notes": "Semiaquatic megaherbivore that transfers nutrients between land and water.",
    },
    "Rhinoceros": {
        "scientific_name": "Rhinocerotidae",
        "conservation_status": "Vulnerable to Critically Endangered (IUCN)",
        "global_population": "~27,000 across all 5 species",
        "habitat": "Grasslands, floodplains, tropical forests",
        "diet": "Herbivore (grasses, leaves, woody shoots)",
        "activity_pattern": "Crepuscular / Nocturnal",
        "notes": "Heavily threatened by poaching; key indicator of protected-area security.",
    },
    "Gray Wolf": {
        "scientific_name": "Canis lupus",
        "conservation_status": "Least Concern (IUCN)",
        "global_population": "~200,000–250,000 globally",
        "habitat": "Temperate forests, tundra, mountains, grasslands",
        "diet": "Carnivore (deer, elk, wild boar, small mammals)",
        "activity_pattern": "Crepuscular / Nocturnal",
        "notes": "Pack-living apex predator that regulates herbivore populations.",
    },
    "Hyena": {
        "scientific_name": "Crocuta crocuta",
        "conservation_status": "Least Concern (IUCN)",
        "global_population": "~27,000–47,000",
        "habitat": "Savannas, grasslands, semi-deserts",
        "diet": "Carnivore / Scavenger",
        "activity_pattern": "Nocturnal / Crepuscular",
        "notes": "Highly social matriarchal clans; both active hunters and vital scavengers.",
    },
    "Giant Panda": {
        "scientific_name": "Ailuropoda melanoleuca",
        "conservation_status": "Vulnerable (IUCN)",
        "global_population": "~1,864 in the wild",
        "habitat": "Temperate bamboo mountain forests in central China",
        "diet": "Herbivore (99% bamboo)",
        "activity_pattern": "Diurnal / Crepuscular",
        "notes": "Conservation flagship species; spends 10–16 hours daily foraging.",
    },
    "Bison": {
        "scientific_name": "Bos gaurus / Bison bison",
        "conservation_status": "Vulnerable / Near Threatened (IUCN)",
        "global_population": "~13,000–21,000 Indian Gaur; ~30,000 wild American Bison",
        "habitat": "Evergreen & deciduous forests, grasslands",
        "diet": "Herbivore (grasses, leaves, bamboo shoots)",
        "activity_pattern": "Diurnal / Crepuscular",
        "notes": "Largest extant wild bovine; travels in small herds.",
    },
    "Crocodile": {
        "scientific_name": "Crocodylus palustris",
        "conservation_status": "Vulnerable (IUCN)",
        "global_population": "~5,000–8,000 Mugger Crocodiles",
        "habitat": "Freshwater rivers, lakes, marshes",
        "diet": "Carnivore (fish, amphibians, birds, mammals)",
        "activity_pattern": "Diurnal (basking) / Nocturnal (hunting)",
        "notes": "Apex aquatic reptile; regulates freshwater fish populations.",
    },
    "Woolly Mammoth": {
        "scientific_name": "Mammuthus primigenius",
        "conservation_status": "Extinct (IUCN)",
        "global_population": "0 (Extinct ~4,000 years ago)",
        "habitat": "Pleistocene mammoth steppe tundra",
        "diet": "Herbivore (grasses, sedges, tundra shrubs)",
        "activity_pattern": "Diurnal",
        "notes": "Prehistoric elephantid adapted to Ice Age cold with thick fur and curved tusks.",
    },
    "Dodo": {
        "scientific_name": "Raphus cucullatus",
        "conservation_status": "Extinct (IUCN)",
        "global_population": "0 (Extinct c. 1662)",
        "habitat": "Forests of Mauritius",
        "diet": "Frugivore / Omnivore (fallen fruits, seeds, crabs)",
        "activity_pattern": "Diurnal",
        "notes": "Flightless bird endemic to Mauritius; iconic symbol of human-driven extinction.",
    },
    "Thylacine": {
        "scientific_name": "Thylacinus cynocephalus",
        "conservation_status": "Extinct (IUCN)",
        "global_population": "0 (Extinct 1936)",
        "habitat": "Eucalyptus forests, wetlands, grasslands of Tasmania",
        "diet": "Carnivore (marsupials, birds, small mammals)",
        "activity_pattern": "Nocturnal / Crepuscular",
        "notes": "Also known as the Tasmanian Tiger; largest known carnivorous marsupial of modern times.",
    },
    "Human": {
        "scientific_name": "Homo sapiens",
        "conservation_status": "Non-wildlife",
        "global_population": "~8.2 billion",
        "habitat": "Ranger patrol / human presence",
        "diet": "Omnivore",
        "activity_pattern": "Diurnal",
        "notes": "Human activity detected in camera zone; verify whether authorized patrol or intrusion.",
    },
}

_IMAGENET_TO_SPECIES = {
    "tiger": "Bengal Tiger",
    "leopard": "Indian Leopard",
    "jaguar": "Indian Leopard",
    "cheetah": "Cheetah",
    "lion": "Lion",
    "zebra": "Zebra",
    "giraffe": "Giraffe",
    "hippopotamus": "Hippopotamus",
    "indian_elephant": "Asian Elephant",
    "african_elephant": "African Elephant",
    "tusker": "Asian Elephant",
    "boar": "Wild Boar",
    "warthog": "Wild Boar",
    "sloth_bear": "Sloth Bear",
    "american_black_bear": "Sloth Bear",
    "brown_bear": "Sloth Bear",
    "giant_panda": "Giant Panda",
    "peacock": "Indian Peafowl",
    "red_fox": "Red Fox",
    "kit_fox": "Red Fox",
    "grey_fox": "Red Fox",
    "timber_wolf": "Gray Wolf",
    "white_wolf": "Gray Wolf",
    "hyena": "Hyena",
    "macaque": "Bonnet Macaque",
    "langur": "Bonnet Macaque",
    "gazelle": "Spotted Deer",
    "impala": "Spotted Deer",
    "hartebeest": "Sambar Deer",
    "ibex": "Sambar Deer",
    "bison": "Bison",
    "water_buffalo": "Bison",
    "nile_crocodile": "Crocodile",
    "american_alligator": "Crocodile",
}

_species_clf_lock = threading.Lock()
_species_model = None
_species_transforms = None
_species_categories = None


def _get_species_classifier():
    global _species_model, _species_transforms, _species_categories
    if _species_model is not None:
        return _species_model, _species_transforms, _species_categories
    with _species_clf_lock:
        if _species_model is not None:
            return _species_model, _species_transforms, _species_categories
        try:
            import torch
            from torchvision.models import ResNet50_Weights, resnet50

            weights = ResNet50_Weights.DEFAULT
            model = resnet50(weights=weights)
            model.eval()
            _species_model = model
            _species_transforms = weights.transforms()
            _species_categories = weights.meta.get("categories", [])
        except Exception:
            _species_model = False
            _species_transforms = None
            _species_categories = []
    return _species_model, _species_transforms, _species_categories


def _fetch_json(url, timeout=3.0):
    req = urllib.request.Request(url, headers={"User-Agent": "WildSense/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


@lru_cache(maxsize=512)
def lookup_species_online(species_name):
    """Fetch scientific name, status, and summary for ANY world species (extant or extinct) via GBIF + Wikipedia."""
    clean_name = str(species_name or "").strip()
    if not clean_name or clean_name.lower() in {"wildlife (unclassified)", "unknown"}:
        return None

    scientific_name = None
    conservation_status = "Cataloged Species"
    notes = None
    habitat = "Wild / Natural habitat (see taxonomic summary)"
    global_pop = "See regional conservation records"

    # 1. GBIF Species Match for authoritative scientific name
    try:
        gbif_url = f"https://api.gbif.org/v1/species/match?name={urllib.parse.quote(clean_name)}"
        gbif = _fetch_json(gbif_url, timeout=3.0)
        if gbif.get("canonicalName") or gbif.get("scientificName"):
            scientific_name = gbif.get("canonicalName") or gbif.get("scientificName")
            kingdom = gbif.get("kingdom")
            family = gbif.get("family")
            if kingdom or family:
                habitat = f"Taxonomy: {kingdom or 'Animalia'} / Family {family or 'Classified'}"
    except Exception:
        pass

    # 2. Wikipedia REST Summary for ecological description & status
    try:
        wiki_title = urllib.parse.quote(clean_name.replace(" ", "_"))
        wiki_url = f"https://en.wikipedia.org/api/rest_v1/page/summary/{wiki_title}"
        wiki = _fetch_json(wiki_url, timeout=3.0)
        extract = (wiki.get("extract") or "").strip()
        if extract:
            notes = extract[:320] + ("..." if len(extract) > 320 else "")
            lower_ext = extract.lower()
            if "extinct" in lower_ext:
                conservation_status = "Extinct"
                global_pop = "0 (Extinct)"
            elif "critically endangered" in lower_ext:
                conservation_status = "Critically Endangered (IUCN)"
            elif "endangered" in lower_ext:
                conservation_status = "Endangered (IUCN)"
            elif "vulnerable" in lower_ext:
                conservation_status = "Vulnerable (IUCN)"
            elif "near threatened" in lower_ext:
                conservation_status = "Near Threatened (IUCN)"
            elif "least concern" in lower_ext:
                conservation_status = "Least Concern (IUCN)"
            if not scientific_name:
                m = re.search(r"\(([A-Z][a-z]+ [a-z]+)\)", extract)
                if m:
                    scientific_name = m.group(1)
    except Exception:
        pass

    if not scientific_name and not notes:
        return None

    return {
        "scientific_name": scientific_name or clean_name,
        "conservation_status": conservation_status,
        "global_population": global_pop,
        "habitat": habitat,
        "diet": "Natural ecological diet",
        "activity_pattern": "Species-specific",
        "notes": notes or f"{clean_name} matched in global biodiversity catalog.",
    }


def get_species_profile(species_name):
    if species_name in SPECIES_PROFILES:
        return SPECIES_PROFILES[species_name]
    if species_name:
        lower_name = str(species_name).strip().lower()
        for key, prof in SPECIES_PROFILES.items():
            if key.lower() == lower_name or key.lower() in lower_name or lower_name in key.lower():
                return prof
        online = lookup_species_online(species_name)
        if online:
            return online
    return {
        "scientific_name": str(species_name or "Animalia"),
        "conservation_status": "Species Identified",
        "global_population": "Varies by region",
        "habitat": "Natural wildlife habitat",
        "diet": "Species-specific",
        "activity_pattern": "Diurnal / Nocturnal",
        "notes": f"Identified as {species_name or 'wildlife'}. Connect to internet for live Wikipedia/GBIF taxonomy details.",
    }


def classify_animal_species(image_bgr, box=None):
    """Classify a cropped animal bounding box using torchvision ResNet50 when available."""
    if image_bgr is None or image_bgr.size == 0:
        return None
    model, preprocess, categories = _get_species_classifier()
    if not model or model is False:
        return None

    try:
        import torch
        from PIL import Image

        h, w = image_bgr.shape[:2]
        crop = image_bgr
        if box and len(box) >= 4:
            x1, y1, x2, y2 = [int(round(float(v))) for v in box[:4]]
            x1, y1 = max(0, x1), max(0, y1)
            x2, y2 = min(w, x2), min(h, y2)
            if x2 > x1 + 10 and y2 > y1 + 10:
                crop = image_bgr[y1:y2, x1:x2]

        rgb = cv2.cvtColor(crop, cv2.COLOR_BGR2RGB)
        pil_img = Image.fromarray(rgb)
        tensor = preprocess(pil_img).unsqueeze(0)
        with torch.no_grad():
            probs = torch.nn.functional.softmax(model(tensor)[0], dim=0)
            top_probs, top_idxs = torch.topk(probs, 5)
        for p, idx in zip(top_probs.tolist(), top_idxs.tolist()):
            if idx < len(categories):
                raw_cat = categories[idx].lower().replace(" ", "_")
                for key, mapped in _IMAGENET_TO_SPECIES.items():
                    if key in raw_cat:
                        return {"species": mapped, "species_confidence": round(float(p), 4)}
                if p >= 0.08:
                    return {"species": categories[idx].title(), "species_confidence": round(float(p), 4)}
    except Exception:
        return None
    return None


def enrich_detections_with_species(detections, species_hint=None, image_bgr=None):
    """Attach species labels and full species profiles while preserving box/label for app.js."""
    enriched = []
    for det in detections or []:
        category = str(det.get("category") or det.get("label") or "animal").lower()
        box = det.get("box") if det.get("box") is not None else det.get("bbox", [])
        species = det.get("species")
        if not species:
            if category == "animal" and species_hint:
                species = str(species_hint).strip()
            elif category == "animal" and image_bgr is not None:
                clf = classify_animal_species(image_bgr, box=box)
                species = clf["species"] if clf else DEFAULT_SPECIES_BY_CLASS["animal"]
            else:
                species = DEFAULT_SPECIES_BY_CLASS.get(category, "Wildlife (Unclassified)")

        profile = get_species_profile(species)
        enriched.append({
            "class_id": det.get("class_id", 0),
            "label": det.get("label") or category,
            "category": category,
            "species": species,
            "confidence": round(float(det.get("confidence", 0.0)), 4),
            "box": box,
            "bbox": box,
            "profile": profile,
        })
    return enriched


def compute_wildlife_stats(detections):
    """Compute species counts, population breakdown, camera counts, and activity charts."""
    species_counts = Counter()
    camera_counts = Counter()
    species_cameras = defaultdict(set)
    daily_counts = defaultdict(int)
    hourly_counts = defaultdict(int)

    for row in detections or []:
        species = row.get("species") or "Wildlife (Unclassified)"
        cam_id = row.get("camera_id") or "Unassigned"
        species_counts[species] += 1
        camera_counts[cam_id] += 1
        species_cameras[species].add(cam_id)

        ts = row.get("detected_at") or row.get("created_at")
        if ts:
            try:
                dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
                daily_counts[dt.strftime("%Y-%m-%d")] += 1
                hourly_counts[f"{dt.hour:02d}:00"] += 1
            except ValueError:
                pass

    most_active_camera = camera_counts.most_common(1)[0][0] if camera_counts else None
    top_species = species_counts.most_common(1)[0][0] if species_counts else None

    species_details = []
    for sp, cnt in species_counts.most_common():
        prof = get_species_profile(sp)
        species_details.append({
            "species": sp,
            "count": cnt,
            "cameras": sorted(species_cameras[sp]),
            **prof,
        })

    return {
        "total_detections": len(detections or []),
        "unique_species": len(species_counts),
        "most_active_camera": most_active_camera,
        "top_species": top_species,
        "species_distribution": [
            {"species": sp, "count": cnt} for sp, cnt in species_counts.most_common()
        ],
        "species_details": species_details,
        "camera_distribution": [
            {"camera_id": cam, "count": cnt} for cam, cnt in camera_counts.most_common()
        ],
        "daily_activity": [
            {"date": day, "count": cnt} for day, cnt in sorted(daily_counts.items())
        ],
        "hourly_activity": [
            {"hour": hr, "count": cnt} for hr, cnt in sorted(hourly_counts.items())
        ],
    }
