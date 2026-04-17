## Team Information
- Name: Risa Yoshida, Yuko Takae
- Andrew ID: ryoshida, ytakae
- Team: Team 9

# Security Awareness Coach
AI-powered security training app for phishing awareness.

## App Features
### Langflow
- Generate phishing email scenarios with Vertex AI
- Analyze user answers with Vertex AI and return feedback
### Streamlit
- Send requests to Langflow to generate a phishing email using `{role}` and `{industry}`
- Display the generated phishing email scenario
- Send requests to Langflow to analyze the user's answer
- Display feedback from the model

## Directory Structure
- `app.py` - Streamlit UI (Langflow integration, scenario generation, answer analysis)
- `requirements.txt`

## How to use
1. pip install -r requirements.txt
2. Set required secrets
   - LANGFLOW_API_KEY
   - LANGFLOW_URL
3. streamlit run app.py