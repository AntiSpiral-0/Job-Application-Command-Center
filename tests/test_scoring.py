import json
from app.scoring import choose_cv, score_job

PROFILE={"technologies":json.dumps({"Java":"verified","Spring Boot":"verified","Angular":"verified"}),"work_authorizations":json.dumps({"Sweden":"right to work"}),"blocked_companies":"[]","blocked_keywords":"[]","excluded_countries":"[]"}
BASE={"title":"Graduate Java Developer","description":"Junior role using Java and Spring Boot. 1 year preferred.","company":"Good Co","country":"Sweden","workplace":"hybrid","expired":0,"published_at":None}

def test_strong_junior_score_is_explained():
    score,band,reasons,hard=score_job(BASE,PROFILE)
    assert score>=65 and band in {"Viable","Strong match"} and reasons and hard is None

def test_senior_and_legal_hard_filters():
    senior={**BASE,"title":"Principal Architect","description":"10+ years required"}
    assert score_job(senior,PROFILE)[0]<50
    legal={**BASE,"country":"United States","description":"Security clearance required"}
    assert score_job(legal,PROFILE)[3]

def test_missing_preferred_tech_not_hard_reject():
    job={**BASE,"description":"Rust preferred"}
    assert score_job(job,PROFILE)[3] is None

def test_cv_selection():
    docs=[{"id":1,"label":"Mobile React Native","category":"mobile","verified":1,"document_type":"RESUME"},{"id":2,"label":"Java Spring Backend","category":"backend","verified":1,"document_type":"RESUME"}]
    assert choose_cv(BASE,docs)["id"]==2
