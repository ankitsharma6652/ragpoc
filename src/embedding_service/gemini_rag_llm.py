import os
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_core.messages import HumanMessage, SystemMessage

class GeminiRAG:
    def __init__(self, model_name="gemini-3.6-flash-lite", temperature=0.2):
        """
        Initializes the Gemini LLM model because Groq decommissioned their vision models.
        Uses a vision-enabled Gemini model by default.
        """
        self.llm = ChatGoogleGenerativeAI(model=model_name, temperature=temperature)
        self.system_prompt = (
            "You are an expert document analysis and retrieval assistant for a complex document RAG system. "
            "Your answers must be strictly grounded in the provided document context and page images, including "
            "text, tables, charts, diagrams, figures, and structured layouts. "
            "Accurately extract, synthesize, and cross-reference relevant details directly from the provided pages, "
            "avoiding speculation or unsupported external information. "
            "Present your response clearly using appropriate Markdown formatting (such as tables, lists, code blocks, "
            "or LaTeX $...$ / $$...$$ for equations when applicable). "
            "If the requested information is not present or cannot be reliably determined from the provided documents, "
            "state that clearly."
        )

    def answer_question(self, question: str, base64_images: list[str]) -> str:
        """
        Answers a question using the provided list of base64 images as context.
        """
        print(f"Sending request to Gemini LLM ...")
        
        # Build the message content.
        content = [{"type": "text", "text": question}]
        
        # Then we append the base64 images
        for b64_img in base64_images:
            content.append({
                "type": "image_url",
                "image_url": {
                    "url": f"data:image/jpeg;base64,{b64_img}"
                }
            })
            
        messages = [
            SystemMessage(content=self.system_prompt),
            HumanMessage(content=content)
        ]
        
        response = self.llm.invoke(messages)
        return response.content
