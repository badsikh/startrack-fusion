from langchain.vectorstores import Chroma
from langchain.text_splitter import RecursiveCharacterTextSplitter
from langchain_ollama import OllamaEmbeddings
from langchain_ollama import ChatOllama
from langchain.chains import VectorDBQA
from langchain.document_loaders import TextLoader

class VectorDB_QA():
    def __init__(self):
        base_path='/home/yuyuan/Project/knowledge_graph/llm_code'
        self.persist_directory = base_path+'/chroma_langchain_db_test'

        # embedding_model='nomic-embed-text'
        # embedding_model='mxbai-embed-large'
        embedding_model='jeffh/intfloat-multilingual-e5-large-instruct:f16'
        self.embedding = OllamaEmbeddings(model=embedding_model)

        # llm_model='deepseek-r1:70b'
        llm_model='qwen2.5:14b'
        self.llm = ChatOllama(model=llm_model)

        self.text_input='/home/yuyuan/Project/knowledge_graph/graphrag/ragtest/input/《西游记》.txt'


    # 对文本矢量化并存储在本地
    def create_DB(self):
        # 用来加载文本文件,指定文件使用tf-8编码读取，以确保正确处理非ASCII字符。
        loader = TextLoader(self.text_input,encoding='utf-8')
        documents = loader.load()

        # 用于将长文本拆分成较小的段，便于嵌入和大模型处理。
        text_splitter = RecursiveCharacterTextSplitter(chunk_size=512, chunk_overlap=64)
        texts = text_splitter.split_documents(documents)
    
        # 从文本块生成嵌入，并将嵌入存储在Chroma向量数据库中，同时设置数据库持久化路径。
        vectordb = Chroma.from_documents(documents=texts, embedding=self.embedding,persist_directory=self.persist_directory)

        # 将数据库的当前状态写入磁盘，以便在后续重启时加载和使用。
        vectordb.persist()

    def load_DB(self):
        # 使用本地矢量数据库创建矢量数据库实例
        vectordb = Chroma(persist_directory=self.persist_directory, embedding_function=self.embedding)

        # VectorDBQA用于构建基于向量数据库（Vector Database）的问答系统。它结合了语言模型（如 OpenAI GPT）和向量搜索技术，能够从大规模文档集合中检索相关信息并生成答案。
        # 处理基于向量数据库的查询回答任务。
        # "stuff"：意味着模型将所有的上下文一次性处理。
        self.QA = VectorDBQA.from_chain_type(llm=self.llm, chain_type="stuff", vectorstore=vectordb)

    #基于知识库问答
    def ask(self,query):
        result = self.QA.run(query)
        return result

VectorDB_qa=VectorDB_QA()
# VectorDB_qa.create_DB()
VectorDB_qa.load_DB()

querys=['子母河在哪，控制输出在30字以内',
        '玉帝和唐僧什么关系，控制输出在30字以内',
        '唐僧的徒弟是谁，控制输出在30字以内',
        '三打白骨精故事概述，控制输出在300字以内'
        ]
responses=[]
for query in querys:
    response = VectorDB_qa.ask(query)
    responses.append(response.split('</think>')[-1].replace('\n',''))
print (responses)